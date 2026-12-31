"""Autenticación, idempotencia y envoltura de respuesta de la API de gastos.

Sección 8 de CLAUDE.md. Todo endpoint pasa por `ferommis_api_endpoint`.
"""

import functools
import json
import logging
import time
import uuid

from odoo import _, fields
from odoo.http import request

from ..services.errors import ApiError

_logger = logging.getLogger(__name__)

# Ventana de validez de X-Timestamp, en segundos.
TIMESTAMP_WINDOW = 300


def _json_response(payload, status=200, headers=None):
    """Respuesta JSON con la envoltura del contrato.

    V1 verificada (sección 14 de CLAUDE.md): en Odoo 19 la firma es
    `make_json_response(data, headers=None, cookies=None, status=200)`.
    """
    return request.make_json_response(
        payload, headers=list((headers or {}).items()), status=status
    )


def ok(data=None, warnings=None, status=200, request_id=None, headers=None):
    return _json_response(
        {
            "success": True,
            "data": data,
            "error": None,
            "warnings": warnings or [],
            "request_id": request_id,
        },
        status=status,
        headers=headers,
    )


def fail(error, request_id=None):
    return _json_response(
        {
            "success": False,
            "data": None,
            "error": {
                "code": error.code,
                "message": error.message,
                "ref": error.ref,
                "field": error.field,
                "details": error.details,
            },
            "warnings": [],
            "request_id": request_id,
        },
        status=error.status,
    )


def _remote_ip():
    """IP de origen, respetando X-Forwarded-For sólo si el proxy es de confianza."""
    httprequest = request.httprequest
    direct = httprequest.remote_addr
    trusted = (
        request.env["ir.config_parameter"]
        .sudo()
        .get_param("ferommis_gastos_api.trusted_proxies", "")
    )
    trusted_ips = {ip.strip() for ip in trusted.split(",") if ip.strip()}
    if direct in trusted_ips:
        forwarded = httprequest.headers.get("X-Forwarded-For", "")
        if forwarded:
            # El primer elemento es el cliente original.
            return forwarded.split(",")[0].strip()
    return direct


def _check_rate_limit(client, now):
    """Cuenta las peticiones del último minuto contra el límite del cliente."""
    if client.rate_limit_per_min <= 0:
        return
    window_start = fields.Datetime.subtract(now, seconds=60)
    count = (
        request.env["ferommis.api.log"]
        .sudo()
        .search_count(
            [("client_id", "=", client.id), ("create_date", ">=", window_start)]
        )
    )
    if count >= client.rate_limit_per_min:
        raise ApiError("RATE_001")


def _authenticate(raw_body):
    """Resuelve y valida el cliente de la petición. Devuelve el recordset."""
    headers = request.httprequest.headers
    api_key = headers.get("X-API-Key")
    if not api_key:
        raise ApiError("AUTH_001")

    client = request.env["ferommis.api.client"].sudo()._find_by_api_key(api_key)
    if not client:
        raise ApiError("AUTH_001")
    if not client.active:
        raise ApiError("AUTH_002")

    timestamp = headers.get("X-Timestamp", "")
    try:
        drift = abs(time.time() - int(timestamp))
    except (TypeError, ValueError):
        raise ApiError("AUTH_004", _("X-Timestamp ausente o no numérico"))
    if drift > TIMESTAMP_WINDOW:
        raise ApiError("AUTH_004")

    signature = headers.get("X-Signature", "")
    if not client._check_signature(timestamp, raw_body, signature):
        raise ApiError("AUTH_003")

    allowed = {ip.strip() for ip in (client.allowed_ips or "").split(",") if ip.strip()}
    if allowed and _remote_ip() not in allowed:
        raise ApiError("AUTH_005")

    return client


def _find_replay(client, idempotency_key):
    """Devuelve la bitácora de una petición previa exitosa con la misma clave."""
    if not idempotency_key:
        return request.env["ferommis.api.log"].browse()
    return (
        request.env["ferommis.api.log"]
        .sudo()
        .search(
            [
                ("client_id", "=", client.id),
                ("idempotency_key", "=", idempotency_key),
                ("status_code", ">=", 200),
                ("status_code", "<", 300),
            ],
            limit=1,
        )
    )


def ferommis_api_endpoint(requires_idempotency=False):
    """Decorador que aplica autenticación, idempotencia, bitácora y envoltura.

    El handler recibe `payload` (dict ya parseado) y devuelve una tupla
    `(data, warnings)` o `(data, warnings, status)`, o lanza `ApiError`. Nunca
    construye la respuesta él mismo.
    """

    def decorator(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            started = time.monotonic()
            request_id = uuid.uuid4().hex
            httprequest = request.httprequest
            raw_body = httprequest.get_data() or b""
            log_model = request.env["ferommis.api.log"].sudo()
            client = request.env["ferommis.api.client"].browse()
            log = log_model.browse()
            idempotency_key = httprequest.headers.get("X-Idempotency-Key")

            try:
                client = _authenticate(raw_body)
                _check_rate_limit(client, fields.Datetime.now())

                if requires_idempotency and not idempotency_key:
                    raise ApiError(
                        "VAL_003", _("Falta el encabezado X-Idempotency-Key"), field="X-Idempotency-Key"
                    )

                replay = _find_replay(client, idempotency_key)
                if replay:
                    # Reejecutar no es opción: se devuelve la respuesta original.
                    stored = json.loads(replay.response_body or "{}")
                    return _json_response(
                        stored,
                        status=replay.status_code or 200,
                        headers={"X-Idempotent-Replay": "true"},
                    )

                payload = {}
                if raw_body:
                    try:
                        payload = json.loads(raw_body.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        raise ApiError("VAL_001")
                    if not isinstance(payload, dict):
                        raise ApiError("VAL_001", _("El cuerpo debe ser un objeto JSON"))

                # La bitácora se crea ANTES de ejecutar, para cerrar la ventana de
                # concurrencia: el índice único sobre (client_id, idempotency_key)
                # es lo que impide que dos peticiones simultáneas se procesen.
                log = log_model.create(
                    {
                        "client_id": client.id,
                        "request_id": request_id,
                        "endpoint": httprequest.path,
                        "method": httprequest.method,
                        "idempotency_key": idempotency_key,
                        "remote_ip": _remote_ip(),
                        "request_body": json.dumps(
                            log_model._mask(payload), ensure_ascii=False
                        )[:1000000],
                    }
                )
                request.env.cr.flush()

                request.update_env(user=client.user_id.id)
                result = method(self, payload=payload, client=client, **kwargs)
                # (data, warnings) o (data, warnings, status): un POST que encuentra
                # el recurso ya creado e idéntico responde 200 en lugar de 201.
                if len(result) == 3:
                    data, warnings, status = result
                else:
                    data, warnings = result
                    status = 201 if httprequest.method == "POST" else 200

                body = {
                    "success": True,
                    "data": data,
                    "error": None,
                    "warnings": warnings or [],
                    "request_id": request_id,
                }
                log.sudo().write(
                    {
                        "status_code": status,
                        "response_body": json.dumps(body, ensure_ascii=False)[:1000000],
                        "duration_ms": int((time.monotonic() - started) * 1000),
                    }
                )
                client.sudo().last_call_at = fields.Datetime.now()
                return _json_response(body, status=status)

            except ApiError as error:
                request.env.cr.rollback()
                _log_failure(log_model, log, client, request_id, httprequest,
                             idempotency_key, error.code, error.status, started)
                return fail(error, request_id=request_id)

            except Exception:  # noqa: BLE001 - el detalle va al log, no al cliente
                request.env.cr.rollback()
                _logger.exception("Error no controlado en %s [%s]", httprequest.path, request_id)
                _log_failure(log_model, log, client, request_id, httprequest,
                             idempotency_key, "SRV_001", 500, started)
                return fail(ApiError("SRV_001"), request_id=request_id)

        return wrapper

    return decorator


def _log_failure(log_model, log, client, request_id, httprequest, idempotency_key,
                 code, status, started):
    """Registra el fallo después del rollback, en su propia transacción.

    El rollback descartó el registro creado al inicio, así que se vuelve a crear con
    el resultado. La clave de idempotencia se guarda en nulo: un error debe poder
    reintentarse con la misma clave.
    """
    try:
        log_model.create(
            {
                "client_id": client.id if client else False,
                "request_id": request_id,
                "endpoint": httprequest.path,
                "method": httprequest.method,
                "idempotency_key": None,
                "remote_ip": httprequest.remote_addr,
                "status_code": status,
                "error_code": code,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        )
        request.env.cr.commit()
    except Exception:  # noqa: BLE001
        _logger.exception("No se pudo registrar el fallo %s en la bitácora", request_id)
