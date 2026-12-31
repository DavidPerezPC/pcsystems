from odoo import _, api, fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    ferommis_created_by_integration = fields.Boolean(
        string="Creado por la integración DataPixel",
        copy=False,
        help="Alta automática a partir del RFC emisor de un CFDI. "
        "Conviene revisar estos contactos periódicamente.",
    )

    @api.model
    def _ferommis_find_or_create_supplier(self, rfc, nombre, company):
        """Devuelve el proveedor con ese RFC, creándolo si no existe.

        El RFC es la clave natural. La búsqueda ignora mayúsculas y espacios, que es
        como llegan desde el CFDI.
        """
        normalized = (rfc or "").strip().upper()
        if not normalized:
            return self.browse()
        partner = self.search(
            [
                ("vat", "=ilike", normalized),
                "|",
                ("company_id", "=", False),
                ("company_id", "=", company.id),
            ],
            limit=1,
        )
        if partner:
            return partner
        return self.create(
            {
                "name": (nombre or normalized).strip(),
                "vat": normalized,
                "country_id": self.env.ref("base.mx").id,
                "company_type": "company",
                "supplier_rank": 1,
                "ferommis_created_by_integration": True,
                "comment": _("Alta automática desde la integración de gastos DataPixel."),
            }
        )
