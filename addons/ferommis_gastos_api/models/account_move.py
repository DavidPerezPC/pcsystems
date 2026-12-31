from odoo import fields, models

PAYMENT_METHODS = [
    ("tarjeta", "Tarjeta"),
    ("efectivo", "Efectivo"),
    ("transferencia", "Transferencia"),
]


class AccountMove(models.Model):
    _inherit = "account.move"

    ferommis_external_ref = fields.Char(
        string="Referencia DataPixel",
        index=True,
        copy=False,
        help="FERO-GASTO-{id}. Clave de idempotencia de negocio: garantiza que un "
        "gasto reenviado no genere una segunda factura.",
    )
    ferommis_cfdi_uuid = fields.Char(
        string="UUID fiscal (DataPixel)",
        index=True,
        copy=False,
        help="Folio fiscal del CFDI tal como lo envía DataPixel.",
    )
    ferommis_batch_id = fields.Many2one(
        "ferommis.gastos.batch", string="Lote de comprobación", index=True, copy=False
    )
    ferommis_payment_method = fields.Selection(
        PAYMENT_METHODS, string="Método de pago DataPixel", copy=False
    )
    ferommis_collaborator_code = fields.Char(string="Colaborador", copy=False)
    ferommis_comprobado_at = fields.Datetime(string="Comprobado en DataPixel", copy=False)
    ferommis_non_deductible = fields.Boolean(string="No deducible", copy=False)
    ferommis_payload_hash = fields.Char(
        string="Huella del envío DataPixel",
        copy=False,
        help="SHA-256 del payload de la comprobación (con los comprobantes reducidos a su "
        "propia huella). Distingue un reenvío idéntico (200) de uno modificado (BIZ_010).",
    )

    # Índices parciales, no constraints: account_move tiene millones de renglones sin
    # estos campos y un UNIQUE normal indexaría todos los nulos sin necesidad. El
    # WHERE los deja fuera y además documenta que el nulo es el caso corriente.
    _ferommis_external_ref_uniq = models.UniqueIndex(
        "(ferommis_external_ref, company_id) WHERE ferommis_external_ref IS NOT NULL",
        "Ese gasto de DataPixel ya tiene factura en esta compañía.",
    )
    _ferommis_cfdi_uuid_uniq = models.UniqueIndex(
        "(ferommis_cfdi_uuid, company_id) WHERE ferommis_cfdi_uuid IS NOT NULL",
        "Ese UUID fiscal ya está registrado en esta compañía.",
    )
