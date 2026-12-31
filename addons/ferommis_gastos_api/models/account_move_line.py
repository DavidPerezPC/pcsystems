from odoo import fields, models


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    # Apuntes que agrega una comprobación sin factura: no deducible (601.83.001) o el
    # 107.01.001 de un depósito, dentro del asiento de la línea del lote (5.4, 5.4.1).
    # No es único: una comprobación de no deducible puede traer varias líneas.
    ferommis_external_ref = fields.Char(string="Comprobación DataPixel", index="btree_not_null",
                                        copy=False)
    ferommis_voucher_id = fields.Many2one("ferommis.gastos.voucher", index="btree_not_null",
                                          copy=False, ondelete="restrict")

    def _get_aml_values(self, **kwargs):
        """El widget de conciliación recrea los apuntes de la línea de extracto con esto.

        Al agregar otro apunte, `account_accountant` borra y vuelve a crear las líneas de
        base con un juego fijo de campos: sin esto, los apuntes de una comprobación
        perderían su referencia y su producto (V9).
        """
        values = super()._get_aml_values(**kwargs)
        if self.ferommis_voucher_id:
            values.setdefault("ferommis_external_ref", self.ferommis_external_ref)
            values.setdefault("ferommis_voucher_id", self.ferommis_voucher_id.id)
            values.setdefault("product_id", self.product_id.id)
        return values
