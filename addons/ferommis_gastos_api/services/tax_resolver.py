"""Traducción de claves de impuesto de DataPixel a impuestos de Odoo.

Sección 5.4 de CLAUDE.md. ISH es el caso especial: no es un impuesto de Odoo sino
una línea contable a la cuenta de impuesto local del tipo de gasto.
"""

from odoo import _

from .errors import ApiError

# Claves que NO se traducen a un account.tax porque se materializan como línea.
LINE_ONLY_KEYS = {"ISH"}


class TaxResolver:
    """Resuelve impuestos con caché por lote, para no repetir búsquedas."""

    def __init__(self, env, company):
        self.env = env
        self.company = company
        self._cache = {}

    def resolve(self, clave, tasa, ref=None):
        """Devuelve el account.tax de una clave y tasa.

        Lanza VAL_023 si la clave no está mapeada. Para ISH devuelve un recordset
        vacío: quien llama debe convertirla en línea.
        """
        if clave in LINE_ONLY_KEYS:
            return self.env["account.tax"].browse()

        key = (clave, str(tasa))
        if key in self._cache:
            return self._cache[key]

        tax = self.env["ferommis.tax.map"]._resolve(clave, tasa, self.company)
        if not tax:
            raise ApiError(
                "VAL_023",
                _(
                    "No hay impuesto de Odoo mapeado para la clave %(clave)s "
                    "con tasa %(tasa)s",
                    clave=clave,
                    tasa=tasa,
                ),
                ref=ref,
                field="impuestos.clave",
            )
        self._cache[key] = tax
        return tax

    def resolve_many(self, impuestos, ref=None):
        """Devuelve el recordset de impuestos de una línea."""
        taxes = self.env["account.tax"].browse()
        for item in impuestos or []:
            clave = item.get("clave")
            if not clave:
                raise ApiError("VAL_003", _("Falta la clave del impuesto"), ref=ref,
                               field="impuestos.clave")
            taxes |= self.resolve(clave, item.get("tasa") or 0, ref=ref)
        return taxes
