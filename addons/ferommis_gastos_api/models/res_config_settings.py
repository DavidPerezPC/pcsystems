from odoo import api, fields, models

PARAM = "ferommis_gastos_api."


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    # --- Cuentas de las reglas contables de DataPixel (sección 5.2 de CLAUDE.md) ---
    ferommis_non_deductible_account_id = fields.Many2one(
        "account.account",
        string="Cuenta de no deducibles",
        help="Regla 1: todo el importe de un gasto marcado como no deducible va a "
        "esta cuenta. En FEROMMIS, 601.83.001.",
    )
    ferommis_debtor_account_id = fields.Many2one(
        "account.account",
        string="Cuenta de funcionarios y empleados",
        help="Contrapartida del depósito del sobrante y del corte de mes (5.4.1, 5.8). "
        "Debe ser conciliable. En FEROMMIS, 107.01.001.",
    )
    ferommis_adjustment_account_id = fields.Many2one(
        "account.account",
        string="Cuenta de ajuste de centavos",
        help="Regla 5: recibe el importe de ajuste_edc.",
    )
    ferommis_tip_account_id = fields.Many2one(
        "account.account",
        string="Cuenta de propina por omisión",
        help="Regla 4: se usa cuando el gasto trae propina sin cuenta asignada. "
        "Si se deja vacío, la propina sin cuenta va a no deducibles.",
    )

    # --- Diarios ---
    ferommis_purchase_journal_id = fields.Many2one(
        "account.journal",
        string="Diario de compras",
        domain="[('type', '=', 'purchase')]",
        help="Diario donde se crean las facturas de proveedor de los gastos.",
    )

    # --- Tolerancias y límites ---
    ferommis_cent_tolerance = fields.Float(
        string="Tolerancia de centavos",
        digits=(12, 2),
        help="Diferencia máxima aceptada entre lo que calcula Odoo y lo que envía "
        "DataPixel. Por debajo se fuerza el valor recibido con advertencia; por "
        "encima se rechaza el lote.",
    )
    ferommis_max_gastos_per_batch = fields.Integer(
        string="Máximo de gastos por lote",
        help="Por encima de este número, DataPixel debe paginar el lote.",
    )
    ferommis_max_attachment_mb = fields.Integer(
        string="Tamaño máximo por comprobante (MB)",
    )
    ferommis_trusted_proxies = fields.Char(
        string="Proxies de confianza",
        help="IPs separadas por comas cuyo encabezado X-Forwarded-For se considera "
        "fiable al validar la IP de origen. Vacío significa no confiar en el "
        "encabezado y usar la IP de la conexión.",
    )

    @api.model
    def get_values(self):
        values = super().get_values()
        params = self.env["ir.config_parameter"].sudo()
        values.update(
            ferommis_non_deductible_account_id=int(
                params.get_param(PARAM + "non_deductible_account_id", 0)
            )
            or False,
            ferommis_debtor_account_id=int(params.get_param(PARAM + "debtor_account_id", 0))
            or False,
            ferommis_adjustment_account_id=int(
                params.get_param(PARAM + "adjustment_account_id", 0)
            )
            or False,
            ferommis_tip_account_id=int(params.get_param(PARAM + "tip_account_id", 0))
            or False,
            ferommis_purchase_journal_id=int(
                params.get_param(PARAM + "purchase_journal_id", 0)
            )
            or False,
            ferommis_cent_tolerance=float(
                params.get_param(PARAM + "cent_tolerance", "0.02")
            ),
            ferommis_max_gastos_per_batch=int(
                params.get_param(PARAM + "max_gastos_per_batch", "500")
            ),
            ferommis_max_attachment_mb=int(
                params.get_param(PARAM + "max_attachment_mb", "10")
            ),
            ferommis_trusted_proxies=params.get_param(PARAM + "trusted_proxies", ""),
        )
        return values

    def set_values(self):
        super().set_values()
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(
            PARAM + "non_deductible_account_id",
            self.ferommis_non_deductible_account_id.id or 0,
        )
        params.set_param(
            PARAM + "adjustment_account_id", self.ferommis_adjustment_account_id.id or 0
        )
        params.set_param(PARAM + "debtor_account_id", self.ferommis_debtor_account_id.id or 0)
        params.set_param(PARAM + "tip_account_id", self.ferommis_tip_account_id.id or 0)
        params.set_param(
            PARAM + "purchase_journal_id", self.ferommis_purchase_journal_id.id or 0
        )
        params.set_param(PARAM + "cent_tolerance", self.ferommis_cent_tolerance or 0.02)
        params.set_param(
            PARAM + "max_gastos_per_batch", self.ferommis_max_gastos_per_batch or 500
        )
        params.set_param(
            PARAM + "max_attachment_mb", self.ferommis_max_attachment_mb or 10
        )
        params.set_param(PARAM + "trusted_proxies", self.ferommis_trusted_proxies or "")
