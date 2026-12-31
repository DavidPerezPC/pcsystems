"""Comprobación aplicada a un lote. Secciones 5.3, 5.4, 5.4.1 y 5.7 de CLAUDE.md.

Registro de control de cada comprobación, sea cual sea su tipo: guarda la huella del
envío (idempotencia de negocio, 5.7) y apunta a lo que creó en contabilidad. Lo
necesita la reversión (fase 7) y el detalle del lote (`GET /lotes/{lote}`).
"""

from odoo import fields, models

VOUCHER_KINDS = [
    ("factura", "Factura"),
    ("no_deducible", "No deducible"),
    ("deposito", "Depósito de sobrante"),
]


class FerommisGastosVoucher(models.Model):
    _name = "ferommis.gastos.voucher"
    _description = "Comprobación de DataPixel"
    _order = "id desc"
    _rec_name = "external_id"

    external_id = fields.Char(string="Comprobación DataPixel", required=True, index=True,
                              readonly=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    batch_id = fields.Many2one("ferommis.gastos.batch", string="Lote", required=True,
                               readonly=True, index=True, ondelete="restrict")
    kind = fields.Selection(VOUCHER_KINDS, string="Tipo", required=True, readonly=True)
    amount = fields.Monetary(string="Importe", readonly=True, currency_field="currency_id")
    date = fields.Date(string="Fecha", readonly=True)
    payload_hash = fields.Char(string="Huella del envío", readonly=True, copy=False)
    move_id = fields.Many2one("account.move", string="Asiento", readonly=True,
                              ondelete="restrict",
                              help="Factura; en no deducible, el asiento de la línea del lote; "
                              "en depósito, el asiento de la línea del depósito.")
    move_line_ids = fields.One2many("account.move.line", "ferommis_voucher_id",
                                    string="Apuntes", readonly=True)
    statement_line_id = fields.Many2one("account.bank.statement.line",
                                        string="Línea del depósito", readonly=True,
                                        ondelete="restrict")
    received_at = fields.Datetime(string="Recibida", readonly=True, default=fields.Datetime.now)

    _external_id_company_uniq = models.Constraint(
        "UNIQUE(external_id, company_id)", "Esa comprobación ya está registrada en esta compañía."
    )
