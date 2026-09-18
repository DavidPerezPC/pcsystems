# -*- coding: utf-8 -*-

from odoo import models


class StockLandedCost(models.Model):
    _inherit = "stock.landed.cost"

    def _ferommis_customs_date(self):
        """Fecha del pedimento: la capturada en aduana si el módulo que la agrega está
        instalado (l10n_mx_improvements), y si no, la fecha del costo en destino."""
        self.ensure_one()
        if "customs_date" in self._fields and self.customs_date:
            return self.customs_date
        return self.date
