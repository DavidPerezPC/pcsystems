from odoo import fields, models


class FerommisCollaboratorMap(models.Model):
    _name = "ferommis.collaborator.map"
    _description = "Mapeo de colaboradores de DataPixel a Odoo"
    _order = "codigo"
    _rec_name = "codigo"

    codigo = fields.Char(
        required=True,
        index=True,
        help="Código del colaborador tal como lo envía DataPixel (colaborador_codigo).",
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

    _codigo_company_uniq = models.Constraint(
        "UNIQUE(codigo, company_id)",
        "Ya existe un colaborador con ese código en esta compañía.",
    )
