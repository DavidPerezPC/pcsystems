"""Resolución de referencias de catálogo por ID + clave (5.1.2 de CLAUDE.md).

DataPixel manda el ID de Odoo y la clave que vio en `GET /catalogos`. El
registro se busca por el ID; la clave solo confirma que es el mismo. Si no
coinciden, el catálogo de DataPixel está desactualizado (o el ID es de otra
base) y la referencia se rechaza con `VAL_022`.
"""

from odoo import _


class ReferenceResolver:
    """Junta los problemas de todas las referencias para reportarlos de una vez."""

    def __init__(self, env, company):
        self.env = env
        self.company = company
        self.problems = []

    def resolve(self, model, record_id, code, *, tipo, code_of, domain=(),
                unknown_code="VAL_022", check=None):
        """Devuelve el registro o un recordset vacío (y anota el problema).

        - `code_of(record)` da la clave vigente del registro en Odoo.
        - `domain` restringe lo que se acepta (compañía, tipo, publicado…): un ID
          fuera de él cuenta como inexistente (`unknown_code`).
        - `check(record)` devuelve un motivo (texto) si el registro existe pero no
          sirve para este uso; se reporta con `VAL_022`.
        """
        Model = self.env[model].with_company(self.company)
        record = Model.search([("id", "=", record_id), *domain], limit=1)
        if not record:
            self.problems.append({
                "tipo": tipo, "id": record_id, "codigo": code, "code": unknown_code,
                "motivo": _("El ID no existe o no está disponible para DataPixel"),
            })
            return Model.browse()
        current = code_of(record) or ""
        if current != code:
            self.problems.append({
                "tipo": tipo, "id": record_id, "codigo": code, "code": "VAL_022",
                "codigo_odoo": current,
                "motivo": _("La clave no corresponde al ID: catálogo desactualizado"),
            })
            return Model.browse()
        reason = check(record) if check else None
        if reason:
            self.problems.append({
                "tipo": tipo, "id": record_id, "codigo": code, "code": "VAL_022",
                "motivo": reason,
            })
            return Model.browse()
        return record

    def error_code(self):
        """`VAL_021` si alguna referencia falta por completo de ese tipo, si no `VAL_022`."""
        if any(p["code"] == "VAL_021" for p in self.problems):
            return "VAL_021"
        return "VAL_022"
