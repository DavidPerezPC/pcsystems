"""Validación del payload y conversión de tipos.

DataPixel envía los importes como cadena decimal, no como número: su base usa
DECIMAL(12,2) y convertirlos a float en el camino reintroduce los centavos que
precisamente se quieren evitar. Aquí se pasan a `Decimal`.
"""

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from odoo import _

from .errors import ApiError

CENTS = Decimal("0.01")


def to_decimal(value, field, ref=None, required=True):
    """Convierte una cadena decimal a Decimal. Rechaza float por diseño."""
    if value is None or value == "":
        if required:
            raise ApiError("VAL_003", _("Falta %s", field), ref=ref, field=field)
        return Decimal("0.00")
    if isinstance(value, float):
        raise ApiError(
            "VAL_004",
            _("%s debe venir como cadena decimal, no como número de punto flotante", field),
            ref=ref,
            field=field,
        )
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ApiError("VAL_004", _("%s no es un decimal válido", field), ref=ref, field=field)


def to_date(value, field, ref=None, required=True):
    if not value:
        if required:
            raise ApiError("VAL_003", _("Falta %s", field), ref=ref, field=field)
        return False
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ApiError("VAL_004", _("%s no es una fecha AAAA-MM-DD", field), ref=ref, field=field)


def to_datetime(value, field, ref=None, required=False):
    if not value:
        if required:
            raise ApiError("VAL_003", _("Falta %s", field), ref=ref, field=field)
        return False
    try:
        # Se acepta el sufijo Z, que fromisoformat no entiende antes de 3.11.
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError, AttributeError):
        raise ApiError("VAL_004", _("%s no es una marca de tiempo ISO 8601", field),
                       ref=ref, field=field)


def require(payload, key, field=None, ref=None):
    """Devuelve payload[key] o lanza VAL_003."""
    if key not in payload or payload[key] in (None, ""):
        raise ApiError("VAL_003", _("Falta %s", field or key), ref=ref, field=field or key)
    return payload[key]


def require_list(payload, key, ref=None, allow_empty=False):
    value = payload.get(key)
    if value is None:
        raise ApiError("VAL_003", _("Falta la lista %s", key), ref=ref, field=key)
    if not isinstance(value, list):
        raise ApiError("VAL_004", _("%s debe ser una lista", key), ref=ref, field=key)
    if not value and not allow_empty:
        raise ApiError("VAL_003", _("La lista %s viene vacía", key), ref=ref, field=key)
    return value


def to_record_id(value, field, ref=None):
    """ID de Odoo tomado de `GET /catalogos`: entero JSON positivo (5.1.2)."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ApiError("VAL_004", _("%s debe ser un ID entero positivo de Odoo", field),
                       ref=ref, field=field)
    return value


def reference(payload, prefix, ref=None, required=True, id_key=None, code_key=None):
    """Par ID + clave de una referencia de catálogo (5.1.2).

    Los dos van juntos: si viene uno, el otro es obligatorio (`VAL_003`). Si la
    referencia es opcional y no viene ninguno, devuelve (None, None).
    """
    id_key = id_key or f"{prefix}_id"
    code_key = code_key or f"{prefix}_codigo"
    raw_id = payload.get(id_key)
    code = payload.get(code_key)
    has_id = raw_id not in (None, "")
    has_code = code not in (None, "")
    if not has_id and not has_code:
        if required:
            raise ApiError("VAL_003", _("Faltan %(id)s y %(code)s", id=id_key, code=code_key),
                           ref=ref, field=id_key)
        return None, None
    if not has_id:
        raise ApiError("VAL_003", _("Falta %(id)s: viene %(code)s sin su ID",
                                    id=id_key, code=code_key), ref=ref, field=id_key)
    if not has_code:
        raise ApiError("VAL_003", _("Falta %(code)s: viene %(id)s sin su clave",
                                    id=id_key, code=code_key), ref=ref, field=code_key)
    if not isinstance(code, str):
        raise ApiError("VAL_004", _("%s debe ser una cadena", code_key), ref=ref, field=code_key)
    return to_record_id(raw_id, id_key, ref=ref), code.strip()


def validate_lot(payload):
    """Forma de `POST /lotes` (sección 6.1). Solo estructura y tipos.

    Los catálogos (colaborador, diario) se resuelven en el servicio, que tiene el
    entorno de Odoo a mano.
    """
    external_id = require(payload, "external_id")
    if not isinstance(external_id, str) or len(external_id) > 64:
        raise ApiError("VAL_004", _("external_id debe ser una cadena de hasta 64 caracteres"),
                       field="external_id")
    ref = external_id

    amount = to_decimal(payload.get("importe"), "importe", ref=ref)
    if amount <= 0:
        raise ApiError("VAL_004", _("importe debe ser positivo"), ref=ref, field="importe")
    if amount != amount.quantize(CENTS):
        raise ApiError("VAL_004", _("importe admite a lo más dos decimales"), ref=ref,
                       field="importe")

    moneda = payload.get("moneda") or "MXN"
    if moneda != "MXN":
        raise ApiError("VAL_004", _("Solo se aceptan lotes en MXN"), ref=ref, field="moneda")

    colaborador_id, colaborador_codigo = reference(payload, "colaborador", ref=ref)
    journal_id, journal_code = reference(payload, "journal", ref=ref, code_key="journal_code")
    result = {
        "external_id": external_id,
        "colaborador_id": colaborador_id,
        "colaborador_codigo": colaborador_codigo,
        "journal_id": journal_id,
        "journal_code": journal_code,
        "fecha": to_date(payload.get("fecha"), "fecha", ref=ref),
        "periodo_inicio": to_date(payload.get("periodo_inicio"), "periodo_inicio", ref=ref,
                                  required=False),
        "periodo_fin": to_date(payload.get("periodo_fin"), "periodo_fin", ref=ref,
                               required=False),
        "descripcion": (payload.get("descripcion") or "").strip(),
        "importe": amount.quantize(CENTS),
    }
    if result["periodo_inicio"] and result["periodo_fin"]:
        if result["periodo_fin"] < result["periodo_inicio"]:
            raise ApiError("VAL_004", _("El periodo termina antes de empezar"), ref=ref,
                           field="periodo_fin")
    return result


# ----------------------------------------------------------------------
# Comprobación (6.2)
# ----------------------------------------------------------------------
MAX_VOUCHERS_FILES = 3
EXTRA_LINE_MAX = 500
LINE_TYPES = ("concepto", "impuesto_local")


def _external_id(payload, field="external_id"):
    value = require(payload, field)
    if not isinstance(value, str) or len(value) > 64:
        raise ApiError("VAL_004", _("%s debe ser una cadena de hasta 64 caracteres", field),
                       field=field)
    return value


def _money(value, field, ref, required=True):
    amount = to_decimal(value, field, ref=ref, required=required)
    if amount != amount.quantize(CENTS):
        raise ApiError("VAL_004", _("%s admite a lo más dos decimales", field), ref=ref,
                       field=field)
    return amount


def extra_data_label(extra, ref=None):
    """Segundo renglón de la etiqueta con `datos_adicionales` (5.3.1). '' si no hay."""
    if extra in (None, {}):
        return ""
    if not isinstance(extra, dict):
        raise ApiError("VAL_004", _("datos_adicionales debe ser un objeto"), ref=ref,
                       field="datos_adicionales")
    parts = []
    for key, value in extra.items():
        if isinstance(value, (dict, list)) or isinstance(value, bool):
            raise ApiError("VAL_004", _("datos_adicionales.%s debe ser texto o número", key),
                           ref=ref, field="datos_adicionales")
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        text = str(value).strip()
        if isinstance(value, str) and len(text) == 10:
            try:
                text = date.fromisoformat(text).strftime("%d/%m/%Y")
            except ValueError:
                pass
        label = str(key).replace("_", " ").strip()
        label = label[:1].upper() + label[1:]
        parts.append(f"{label}: {text}")
    line = " · ".join(parts)
    if len(line) > EXTRA_LINE_MAX:
        raise ApiError(
            "VAL_004",
            _("datos_adicionales excede %s caracteres en la etiqueta", EXTRA_LINE_MAX),
            ref=ref, field="datos_adicionales",
        )
    return line


def payload_hash(payload):
    """Huella del payload: el contenido de los comprobantes se reduce a su SHA-256.

    Sirve para distinguir un reenvío idéntico de uno modificado (5.7) sin guardar
    los archivos en la base.
    """
    def reduce(value):
        if isinstance(value, dict):
            return {
                key: (hashlib.sha256(item.encode()).hexdigest()
                      if key == "contenido_base64" and isinstance(item, str) else reduce(item))
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [reduce(item) for item in value]
        return value

    canonical = json.dumps(reduce(payload), sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate_voucher(payload):
    """Forma común de `POST /lotes/{lote}/comprobaciones` (6.2). Solo estructura y tipos.

    Los catálogos y el tipo de comprobación (factura, no deducible, depósito) se
    resuelven en el servicio. Aquí se normalizan importes a Decimal, fechas a date y
    los pares ID + clave (5.1.2).
    """
    ref = _external_id(payload)
    moneda = payload.get("moneda") or "MXN"
    if moneda != "MXN":
        raise ApiError("VAL_004", _("Solo se aceptan comprobaciones en MXN"), ref=ref,
                       field="moneda")

    analytic_id, analytic_code = reference(payload, "analitica", ref=ref, required=False)
    # Solo en el depósito (5.4.1): banco donde se depositó; por omisión el del lote.
    journal_id, journal_code = reference(payload, "journal", ref=ref, required=False,
                                         code_key="journal_code")

    raw_lines = require_list(payload, "lineas", ref=ref)
    lines = []
    for index, raw in enumerate(raw_lines, start=1):
        if not isinstance(raw, dict):
            raise ApiError("VAL_004", _("Cada línea debe ser un objeto"), ref=ref,
                           field="lineas")
        tipo = raw.get("tipo") or "concepto"
        if tipo not in LINE_TYPES:
            # descuento_global: pendiente de confirmar con DataPixel (pregunta 27).
            raise ApiError("VAL_004", _("Tipo de línea no soportado: %s", tipo), ref=ref,
                           field=f"lineas[{index}].tipo")
        product_id, product_code = reference(raw, "producto", ref=ref)
        account_id, account_code = reference(raw, "cuenta", ref=ref, required=False)
        vehicle_id, vehicle_code = reference(raw, "vehiculo", ref=ref, required=False)
        taxes = []
        for tax in raw.get("impuestos") or []:
            if not isinstance(tax, dict) or not tax.get("clave"):
                raise ApiError("VAL_003", _("Falta la clave del impuesto"), ref=ref,
                               field=f"lineas[{index}].impuestos")
            taxes.append({
                "clave": tax["clave"],
                "tasa": to_decimal(tax.get("tasa") or "0", "impuestos.tasa", ref=ref),
                "importe": to_decimal(tax.get("importe"), "impuestos.importe", ref=ref,
                                      required=False),
            })
        lines.append({
            "index": index,
            "orden": raw.get("orden") or index,
            "tipo": tipo,
            "descripcion": (raw.get("descripcion") or "").strip(),
            "producto_id": product_id,
            "producto_codigo": product_code,
            "cuenta_id": account_id,
            "cuenta_codigo": account_code,
            "vehiculo_id": vehicle_id,
            "vehiculo_codigo": vehicle_code,
            "cantidad": to_decimal(raw.get("cantidad") or "1", "cantidad", ref=ref),
            "precio": to_decimal(raw.get("precio") if raw.get("precio") not in (None, "")
                                 else raw.get("importe"), "precio", ref=ref),
            "descuento": _money(raw.get("descuento"), "descuento", ref, required=False),
            "importe": _money(raw.get("importe"), f"lineas[{index}].importe", ref),
            "impuestos": taxes,
        })

    comprobantes = payload.get("comprobantes") or []
    if not isinstance(comprobantes, list):
        raise ApiError("VAL_004", _("comprobantes debe ser una lista"), ref=ref,
                       field="comprobantes")
    if len(comprobantes) > MAX_VOUCHERS_FILES:
        raise ApiError("VAL_042", _("La comprobación trae %(n)s comprobantes; el máximo es "
                                    "%(max)s", n=len(comprobantes), max=MAX_VOUCHERS_FILES),
                       ref=ref, field="comprobantes")

    propina = payload.get("propina") or {}
    if not isinstance(propina, dict):
        raise ApiError("VAL_004", _("propina debe ser un objeto"), ref=ref, field="propina")
    tip_account_id, tip_account_code = reference(propina, "cuenta", ref=ref, required=False)
    proveedor = payload.get("proveedor") or {}
    raw_totals = payload.get("totales") or {}

    return {
        "external_id": ref,
        "analitica_id": analytic_id,
        "analitica_codigo": analytic_code,
        "journal_id": journal_id,
        "journal_code": journal_code,
        "fecha": to_date(payload.get("fecha"), "fecha", ref=ref),
        "fecha_factura": to_date(payload.get("fecha_factura"), "fecha_factura", ref=ref,
                                 required=False),
        "no_factura": (payload.get("no_factura") or "").strip(),
        "uuid_fiscal": (payload.get("uuid_fiscal") or "").strip().upper(),
        "rfc_receptor": (payload.get("rfc_receptor") or "").strip().upper(),
        "forma_pago_cfdi": (payload.get("forma_pago_cfdi") or "").strip(),
        "proveedor": {
            "rfc": (proveedor.get("rfc") or "").strip().upper(),
            "nombre": (proveedor.get("nombre") or "").strip(),
        },
        "totales": {
            key: _money(raw_totals.get(key), f"totales.{key}", ref, required=(key == "total"))
            for key in ("subtotal", "descuento", "iva", "ret_iva", "ret_isr", "imp_hospedaje",
                        "otros_impuestos", "total")
        } if raw_totals else None,
        "importe": _money(payload.get("importe"), "importe", ref, required=False)
        if payload.get("importe") not in (None, "") else None,
        "propina": _money(propina.get("importe"), "propina.importe", ref, required=False),
        "propina_cuenta_id": tip_account_id,
        "propina_cuenta_codigo": tip_account_code,
        "ajuste_edc": _money(payload.get("ajuste_edc"), "ajuste_edc", ref, required=False),
        "no_deducible_nota": (payload.get("no_deducible_nota") or "").strip(),
        "concepto": (payload.get("concepto") or "").strip(),
        "referencia": (payload.get("referencia") or "").strip(),
        "datos_adicionales": extra_data_label(payload.get("datos_adicionales"), ref=ref),
        "lineas": lines,
        "comprobantes": comprobantes,
        "hash": payload_hash(payload),
    }
