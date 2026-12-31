from odoo import api, fields, models

SEQUENCE_CODE = "ferommis.collaborator.map"


class FerommisCollaboratorMap(models.Model):
    _name = "ferommis.collaborator.map"
    _description = "Mapeo de colaboradores de DataPixel a Odoo"
    _order = "codigo"
    _rec_name = "codigo"

    codigo = fields.Char(
        required=True,
        index=True,
        copy=False,
        default=lambda self: self.env._("Nuevo"),
        help="Clave que asigna Odoo (secuencia COL-0001…). DataPixel la recibe en el "
        "catálogo y la manda junto con el ID al abrir un lote (colaborador_id + "
        "colaborador_codigo).",
    )
    nombre = fields.Char()
    partner_id = fields.Many2one(
        "res.partner",
        string="Contacto",
        required=True,
        help="Contacto de la línea de extracto del lote, de los apuntes de no deducible "
        "y del apunte deudor en Funcionarios y Empleados.",
    )
    analytic_account_id = fields.Many2one(
        "account.analytic.account",
        string="Analítica por omisión",
        required=True,
        help="Se usa cuando la comprobación no trae analitica_codigo.",
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    active = fields.Boolean(default=True)

    @api.model_create_multi
    def create(self, vals_list):
        new = self.env._("Nuevo")
        for vals in vals_list:
            if not vals.get("codigo") or vals["codigo"] == new:
                vals["codigo"] = self.env["ir.sequence"].sudo().next_by_code(SEQUENCE_CODE)
        return super().create(vals_list)

    _codigo_company_uniq = models.Constraint(
        "UNIQUE(codigo, company_id)",
        "Ya existe un colaborador con ese código en esta compañía.",
    )
