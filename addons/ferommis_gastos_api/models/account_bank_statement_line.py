from odoo import _, api, fields, models
from odoo.exceptions import UserError

LINE_KINDS = [
    ("lote", "Lote de comprobación"),
    ("deposito", "Depósito de sobrante"),
]


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    ferommis_external_ref = fields.Char(
        string="Referencia DataPixel",
        index=True,
        copy=False,
        help="Identificador del lote, o de la comprobación en las líneas de depósito.",
    )
    ferommis_batch_id = fields.Many2one(
        "ferommis.gastos.batch", string="Lote de comprobación", index=True, copy=False
    )
    ferommis_line_kind = fields.Selection(LINE_KINDS, string="Tipo de línea DataPixel", copy=False)

    _ferommis_external_ref_uniq = models.UniqueIndex(
        "(ferommis_external_ref, company_id) WHERE ferommis_external_ref IS NOT NULL",
        "Esa referencia de DataPixel ya tiene línea de extracto en esta compañía.",
    )

    @api.ondelete(at_uninstall=False)
    def _unlink_except_ferommis_batch(self):
        """La línea de un lote (o de su depósito) es parte de la traza con DataPixel."""
        lines = self.filtered("ferommis_batch_id")
        if lines:
            raise UserError(
                _(
                    "No se puede borrar la línea de extracto del lote %s de DataPixel. "
                    "Para anular un lote use la cancelación del lote.",
                    ", ".join(lines.mapped("ferommis_batch_id.external_id")),
                )
            )

    def _try_auto_reconcile_statement_lines(self, company_id=None):
        """Deja fuera de la autoconciliación las líneas de los lotes (V11).

        La línea de un lote abierto está sin conciliar por diseño: su transitoria es el
        pendiente que irán cubriendo las comprobaciones. Si el cron o la asignación de
        contacto la emparejaran con cualquier factura del colaborador, el pendiente
        dejaría de cuadrar. Este método es el punto común del cron
        (`_cron_try_auto_reconcile_statement_lines`), de la creación con
        `auto_statement_processing` y de la asignación de contacto en el widget.

        Se marca `cron_last_check` en las líneas excluidas para que el cron no las
        vuelva a elegir en cada vuelta.
        """
        ferommis_lines = self.filtered("ferommis_batch_id")
        if ferommis_lines:
            ferommis_lines.write({"cron_last_check": self.env.cr.now()})
        others = self - ferommis_lines
        if not others:
            return None
        return super(AccountBankStatementLine, others)._try_auto_reconcile_statement_lines(
            company_id=company_id
        )
