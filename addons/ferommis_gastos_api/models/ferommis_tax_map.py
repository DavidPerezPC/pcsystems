from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Claves de impuesto que usa DataPixel (gasto_linea_impuesto.clave).
TAX_KEYS = [
    ("IVA16", "IVA 16%"),
    ("IVA8", "IVA 8%"),
    ("IVA0", "IVA 0%"),
    ("EXENTO", "Exento"),
    ("RET_IVA", "Retención de IVA"),
    ("RET_ISR", "Retención de ISR"),
    ("IEPS", "IEPS"),
    # Parte de la factura de gasolina que no causa IVA (el IEPS va incluido en el precio
    # y el CFDI no lo desglosa): línea a la misma cuenta con "No objeto de impuesto".
    ("NO_OBJETO", "No objeto de impuesto"),
    # ISH no se mapea a un impuesto de Odoo: se materializa como línea contable a la
    # cuenta de impuesto local del tipo de gasto (regla 3 de DataPixel). Se incluye
    # en el catálogo para poder validar que la clave es conocida.
    ("ISH", "Impuesto sobre hospedaje (va como línea, no como impuesto)"),
]


class FerommisTaxMap(models.Model):
    _name = "ferommis.tax.map"
    _description = "Mapeo de claves de impuesto de DataPixel a impuestos de Odoo"
    _order = "clave, tasa"

    clave = fields.Selection(TAX_KEYS, required=True, index=True)
    tasa = fields.Float(
        required=True,
        digits=(8, 6),
        help="Tasa tal como la envía DataPixel, por ejemplo 0.160000.",
    )
    tax_id = fields.Many2one(
        "account.tax",
        string="Impuesto en Odoo",
        domain="[('type_tax_use', '=', 'purchase'), ('company_id', '=', company_id)]",
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    active = fields.Boolean(default=True)

    _clave_tasa_company_uniq = models.Constraint(
        "UNIQUE(clave, tasa, company_id)",
        "Ya existe un mapeo para esa clave y tasa en esta compañía.",
    )

    @api.constrains("clave", "tax_id")
    def _check_tax_required(self):
        for record in self:
            if record.clave != "ISH" and not record.tax_id:
                raise ValidationError(
                    _("La clave %s requiere un impuesto de Odoo.", record.clave)
                )

    @api.model
    def _resolve(self, clave, tasa, company):
        """Devuelve el account.tax para una clave y tasa, o un recordset vacío.

        No lanza: quien llama decide si la ausencia es un error (VAL_023) o un caso
        esperado, como ISH.
        """
        mapping = self.search(
            [
                ("clave", "=", clave),
                ("company_id", "=", company.id),
                # La tasa se compara con tolerancia: DECIMAL(8,6) contra float.
                ("tasa", ">=", float(tasa) - 0.0000005),
                ("tasa", "<=", float(tasa) + 0.0000005),
            ],
            limit=1,
        )
        return mapping.tax_id
