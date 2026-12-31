"""Fixtures compartidos por la suite. Sección 12 de CLAUDE.md."""

import base64
import hashlib
import hmac
import json
import time
import uuid

from odoo.tests import HttpCase, tagged  # noqa: F401  (tagged lo usan los módulos hijos)

BASE = "/api/v1/ferommis"


def setup_lot_fixtures(cls):
    """Diario, colaborador y analítica propios de la prueba (no dependen de BAJIO)."""
    env = cls.env
    cls.journal = env["account.journal"].create(
        {"name": "Banco prueba DataPixel", "code": "TFERO", "type": "bank"}
    )
    cls.purchase_journal = env["account.journal"].search(
        [("type", "=", "purchase"), ("company_id", "=", env.company.id)], limit=1
    )
    plan = env["account.analytic.plan"].create({"name": "Plan prueba DataPixel"})
    cls.analytic = env["account.analytic.account"].create(
        {"name": "Analítica prueba", "code": "T99001", "plan_id": plan.id}
    )
    cls.partner = env["res.partner"].create({"name": "Colaborador Prueba DataPixel"})
    cls.collaborator = env["ferommis.collaborator.map"].create(
        {
            "codigo": "COL-T01",
            "nombre": "Colaborador Prueba",
            "partner_id": cls.partner.id,
            "analytic_account_id": cls.analytic.id,
        }
    )


def lot_payload(journal, **overrides):
    """Payload de `POST /lotes` con los pares ID + clave del colaborador y del diario (5.1.2)."""
    collaborator = journal.env["ferommis.collaborator.map"].search(
        [("codigo", "=", "COL-T01")], limit=1
    )
    payload = {
        "external_id": "FERO-LOTE-T512",
        "colaborador_id": collaborator.id,
        "colaborador_codigo": "COL-T01",
        "journal_id": journal.id,
        "journal_code": journal.code,
        "fecha": "2026-11-15",
        "periodo_inicio": "2026-11-09",
        "periodo_fin": "2026-11-15",
        "descripcion": "REEMBOLSO PRUEBA 09-15 NOVIEMBRE 2026",
        "importe": "22265.35",
        "moneda": "MXN",
    }
    payload.update(overrides)
    return payload


SUPPLIER_RFC = "CSI020226MV4"  # CAFE SIRENA, existe en ferommis261120
UUID = "A0A0A0A0-1111-4222-8333-000000000001"


def setup_voucher_fixtures(cls):
    """Productos publicados, impuestos mapeados y ajustes para comprobaciones (fase 4)."""
    env = cls.env
    company = env.company
    Account = env["account.account"]
    expense = Account.search(
        [("account_type", "=", "expense"), ("company_ids", "in", company.id)], limit=3
    )
    cls.expense_account, cls.ish_account, cls.non_deductible = expense[0], expense[1], expense[2]
    cls.other_expense = Account.search(
        [("account_type", "=", "expense"), ("company_ids", "in", company.id),
         ("id", "not in", expense.ids)], limit=1,
    )
    params = env["ir.config_parameter"].sudo()
    params.set_param("ferommis_gastos_api.non_deductible_account_id", cls.non_deductible.id)
    cls.bill_journal = env["account.journal"].search(
        [("type", "=", "purchase"), ("company_id", "=", company.id)], limit=1
    )
    params.set_param("ferommis_gastos_api.purchase_journal_id", cls.bill_journal.id)
    cls.debtor_account = Account.create({
        "name": "Funcionarios y empleados DP", "code": "107.99.901",
        "account_type": "asset_receivable", "reconcile": True,
    })
    params.set_param("ferommis_gastos_api.debtor_account_id", cls.debtor_account.id)

    Tax = env["account.tax"]
    cls.iva16 = Tax.search(
        [("type_tax_use", "=", "purchase"), ("amount", "=", 16), ("amount_type", "=", "percent"),
         ("company_id", "=", company.id)], order="id", limit=1,
    )
    cls.ret_isr = Tax.search(
        [("type_tax_use", "=", "purchase"), ("amount", "=", -10), ("amount_type", "=", "percent"),
         ("company_id", "=", company.id)], order="id", limit=1,
    )
    TaxMap = env["ferommis.tax.map"]
    TaxMap.create({"clave": "IVA16", "tasa": 0.16, "tax_id": cls.iva16.id})
    if cls.ret_isr:
        TaxMap.create({"clave": "RET_ISR", "tasa": 0.10, "tax_id": cls.ret_isr.id})
    cls.no_objeto = Tax.search(
        [("type_tax_use", "=", "purchase"), ("amount", "=", 0), ("name", "ilike", "No objeto"),
         ("company_id", "=", company.id)], limit=1,
    ) or Tax.create({"name": "No objeto DP", "amount": 0, "type_tax_use": "purchase",
                     "company_id": company.id})
    TaxMap.create({"clave": "NO_OBJETO", "tasa": 0.0, "tax_id": cls.no_objeto.id})

    brand = env["fleet.vehicle.model.brand"].create({"name": "Marca DP"})
    model = env["fleet.vehicle.model"].create({"name": "Pickup DP", "brand_id": brand.id})
    cls.vehicle = env["fleet.vehicle"].create(
        {"model_id": model.id, "license_plate": "DP-0001", "company_id": company.id}
    )

    Template = env["product.template"]
    base = {"type": "service", "can_be_expensed": True}
    cls.p_hosp = Template.create(dict(base, name="Hospedaje DP", ferommis_codigo="T-HOSP",
                                      property_account_expense_id=cls.expense_account.id))
    cls.p_ish = Template.create(dict(base, name="ISH DP", ferommis_codigo="T-ISH",
                                     property_account_expense_id=cls.ish_account.id))
    cls.p_nd = Template.create(dict(base, name="Casetas ND DP", ferommis_codigo="T-ND",
                                    ferommis_behavior="no_deducible",
                                    property_account_expense_id=cls.non_deductible.id))
    cls.p_ret = Template.create(dict(base, name="Retorno DP", ferommis_codigo="T-RET",
                                     ferommis_behavior="retorno"))


def cfdi_xml(uuid_fiscal=UUID, rfc=SUPPLIER_RFC, receptor="FER110504SA0", total="1160.00"):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4"
    xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital" Version="4.0"
    Fecha="2026-11-13T10:00:00" SubTotal="1000.00" Total="{total}" Moneda="MXN"
    TipoDeComprobante="I" FormaPago="28" MetodoPago="PUE" LugarExpedicion="36822">
  <cfdi:Emisor Rfc="{rfc}" Nombre="CAFE SIRENA" RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="{receptor}" Nombre="FEROMMIS" UsoCFDI="G03"
      DomicilioFiscalReceptor="80300" RegimenFiscalReceptor="601"/>
  <cfdi:Complemento>
    <tfd:TimbreFiscalDigital Version="1.1" UUID="{uuid_fiscal}"
        FechaTimbrado="2026-11-13T10:05:00" RfcProvCertif="SAT970701NN3"/>
  </cfdi:Complemento>
</cfdi:Comprobante>""".encode()


def attachment(content, tipo="xml", name=None, mime=None):
    return {
        "tipo": tipo,
        "nombre_original": name or f"comprobante.{tipo}",
        "mime": mime or {"xml": "application/xml", "pdf": "application/pdf"}.get(tipo, "image/jpeg"),
        "tamano_bytes": len(content),
        "contenido_base64": base64.b64encode(content).decode(),
    }


def voucher_payload(cls, **overrides):
    """Factura de $1,160.00 (1,000 + IVA 16 %) del proveedor CAFE SIRENA."""
    company = cls.env.company
    payload = {
        "external_id": "FERO-GASTO-T1042",
        "fecha": "2026-11-13",
        "no_factura": "SOCVS-T1",
        "fecha_factura": "2026-11-13",
        "proveedor": {"rfc": SUPPLIER_RFC, "nombre": "CAFE SIRENA"},
        "rfc_receptor": company.vat,
        "uuid_fiscal": UUID,
        "forma_pago_cfdi": "28",
        "moneda": "MXN",
        "totales": {"subtotal": "1000.00", "descuento": "0.00", "iva": "160.00",
                    "ret_iva": "0.00", "ret_isr": "0.00", "imp_hospedaje": "0.00",
                    "otros_impuestos": "0.00", "total": "1160.00"},
        "datos_adicionales": {"motivo_alimento": "Otros", "fecha_real": "2026-11-09"},
        "lineas": [
            {"orden": 1, "tipo": "concepto", "descripcion": "SERVICIOS DE CAFETERÍA AL 16%",
             "producto_id": cls.p_hosp.product_variant_id.id, "producto_codigo": "T-HOSP",
             "cuenta_id": cls.expense_account.id,
             "cuenta_codigo": cls.expense_account.with_company(company).code,
             "cantidad": "1.000", "precio": "1000.000000", "descuento": "0.00",
             "importe": "1000.00",
             "impuestos": [{"clave": "IVA16", "tasa": "0.160000", "base": "1000.00",
                            "importe": "160.00"}]},
        ],
        "comprobantes": [attachment(cfdi_xml(), "xml", "SOCVS-T1.xml"),
                         attachment(b"%PDF-1.4 prueba", "pdf", "SOCVS-T1.pdf")],
    }
    payload.update(overrides)
    return payload


def non_deductible_payload(cls, **overrides):
    """No deducible de $1,499.25 en dos líneas (casetas 1,250.00 + propinas 249.25)."""
    company = cls.env.company
    line = {"producto_id": cls.p_nd.product_variant_id.id, "producto_codigo": "T-ND",
            "cuenta_id": cls.non_deductible.id,
            "cuenta_codigo": cls.non_deductible.with_company(company).code}
    payload = {
        "external_id": "FERO-GASTO-T1050",
        "fecha": "2026-11-14",
        "concepto": "Casetas y propinas sin comprobante",
        "importe": "1499.25",
        "datos_adicionales": {"observacion": "Viaje a planta"},
        "lineas": [dict(line, descripcion="Casetas sin comprobante", importe="1250.00"),
                   dict(line, descripcion="", importe="249.25")],
        "comprobantes": [attachment(b"\xff\xd8 ticket", "foto", "ticket.jpg")],
    }
    payload.update(overrides)
    return payload


def deposit_payload(cls, **overrides):
    """Depósito del sobrante de $2,235.00 con la ficha."""
    payload = {
        "external_id": "FERO-GASTO-T1061",
        "fecha": "2026-11-20",
        "importe": "2235.00",
        "referencia": "Ficha 004417",
        "lineas": [{"producto_id": cls.p_ret.product_variant_id.id, "producto_codigo": "T-RET",
                    "descripcion": "RETORNO DE EFECTIVO", "importe": "2235.00"}],
        "comprobantes": [attachment(b"\xff\xd8 ficha", "foto", "ficha.jpg")],
    }
    payload.update(overrides)
    return payload


class FerommisApiCase(HttpCase):
    """Base con un cliente de API configurado y helpers para firmar peticiones."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.vat = cls.company.vat or "FER950101XX1"

        cls.api_user = cls.env["res.users"].create(
            {
                "name": "DataPixel (técnico)",
                "login": "datapixel.test",
                "group_ids": [
                    (4, cls.env.ref("ferommis_gastos_api.group_integracion").id),
                    (4, cls.env.ref("base.group_user").id),
                ],
            }
        )

        cls.api_key = "test-api-key-abcdefghijklmnop"
        cls.api_secret = "test-secret-qrstuvwxyz0123456789"
        cls.client = cls.env["ferommis.api.client"].create(
            {
                "name": "DataPixel",
                "user_id": cls.api_user.id,
                "company_id": cls.company.id,
                "rate_limit_per_min": 1000,
            }
        )
        cls.client.sudo().write(
            {
                "api_key_hash": hashlib.sha256(cls.api_key.encode()).hexdigest(),
                "api_key_prefix": cls.api_key[:8],
                "secret": cls.api_secret,
            }
        )

    def setUp(self):
        super().setUp()
        # Sesión anónima ligada a la base de prueba. Las rutas son auth='none' y sin
        # sesión Odoo sólo sabe a qué base ir si el dbfilter deja UNA; en desarrollo
        # el filtro suele dejar varias copias y la petición acabaría en 404.
        # DataPixel no manda cookie: en producción la base la fija el dbfilter
        # (sección 2 de CLAUDE.md).
        self.authenticate(None, None)

    # ------------------------------------------------------------------
    def _headers(self, body_bytes, api_key=None, secret=None, timestamp=None,
                 idempotency_key=None):
        """Arma los encabezados firmados tal como los enviaría DataPixel."""
        api_key = api_key if api_key is not None else self.api_key
        secret = secret if secret is not None else self.api_secret
        timestamp = str(timestamp if timestamp is not None else int(time.time()))
        payload = f"{timestamp}.".encode("utf-8") + (body_bytes or b"")
        signature = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-API-Key": api_key,
            "X-Timestamp": timestamp,
            "X-Signature": signature,
        }
        if idempotency_key is not False:
            headers["X-Idempotency-Key"] = idempotency_key or uuid.uuid4().hex
        return headers

    def _call(self, path, payload=None, method="GET", **kwargs):
        """Ejecuta una petición firmada y devuelve (status, cuerpo decodificado)."""
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        headers = self._headers(body, **kwargs)
        url = self.base_url() + BASE + path
        response = self.opener.request(method, url, data=body, headers=headers)
        try:
            parsed = response.json()
        except ValueError:
            parsed = {"raw": response.text}
        return response.status_code, parsed
