"""Abrir y consultar lotes de comprobación. Secciones 5.2, 6.1 y 6.3 de CLAUDE.md."""

from decimal import Decimal

from odoo import _

from .bank_builder import BankBuilder
from .errors import ApiError
from .references import ReferenceResolver
from .schemas import CENTS, validate_lot


def money(value):
    return str(Decimal(str(value or 0)).quantize(CENTS))


class LotService:

    def __init__(self, env, client):
        self.env = env
        self.client = client
        self.company = client.company_id
        self.warnings = []

    # ------------------------------------------------------------------
    def open(self, payload):
        """`POST /lotes`. Devuelve (data, warnings, status)."""
        data = validate_lot(payload)
        ref = data["external_id"]

        existing = self.find(ref)
        if existing:
            differences = self._differences(existing, data)
            if differences:
                raise ApiError(
                    "BIZ_011",
                    _("El lote %s ya existe con otros datos", ref),
                    ref=ref,
                    details=differences,
                )
            return self.serialize(existing), self.warnings, 200

        collaborator, journal = self._resolve(data)

        batch = self.env["ferommis.gastos.batch"].create(
            {
                "external_id": ref,
                "client_id": self.client.id,
                "company_id": self.company.id,
                "collaborator_id": collaborator.id,
                "journal_id": journal.id,
                "date": data["fecha"],
                "periodo_inicio": data["periodo_inicio"],
                "periodo_fin": data["periodo_fin"],
                "description": data["descripcion"] or self._default_description(
                    collaborator, data
                ),
                "amount": float(data["importe"]),
            }
        )
        line = BankBuilder(self.env, self.company).create_lot_line(
            batch,
            journal,
            collaborator.partner_id,
            data["fecha"],
            data["importe"],
            batch.description,
        )
        batch.statement_line_id = line
        return self.serialize(batch), self.warnings, 201

    def get(self, ref):
        """`GET /lotes/{lote}`."""
        batch = self.find(ref)
        if not batch:
            raise ApiError("NOT_FOUND", _("No existe el lote %s", ref), ref=ref, field="lote")
        return self.serialize(batch, detail=True), []

    def find(self, ref):
        return self.env["ferommis.gastos.batch"].search(
            [("external_id", "=", ref), ("company_id", "=", self.company.id)], limit=1
        )

    # ------------------------------------------------------------------
    def serialize(self, batch, detail=False):
        line = batch.statement_line_id
        result = {
            "lote": batch.external_id,
            "batch_id": batch.id,
            "statement_line_id": line.id or None,
            "move_name": line.move_id.name or None,
            "estado": batch.state,
            "colaborador": batch.collaborator_id.codigo,
            "colaborador_id": batch.collaborator_id.id,
            "journal_id": batch.journal_id.id,
            "journal_code": batch.journal_id.code,
            "fecha": batch.date.isoformat(),
            "importe": money(batch.amount),
            "comprobado": money(batch.amount_checked),
            "pendiente": money(batch.amount_pending),
        }
        if detail:
            result.update(
                {
                    "descripcion": batch.description or "",
                    "periodo_inicio": batch.periodo_inicio.isoformat() if batch.periodo_inicio else None,
                    "periodo_fin": batch.periodo_fin.isoformat() if batch.periodo_fin else None,
                    "conciliado": bool(line.is_reconciled),
                    "fecha_corte": batch.cut_date.isoformat() if batch.cut_date else None,
                    "comprobaciones": [
                        {
                            "comprobacion": voucher.external_id,
                            "tipo": voucher.kind,
                            "move_id": voucher.move_id.id,
                            "move_name": voucher.move_id.name,
                            "importe": money(voucher.amount),
                            "estado": voucher.move_id.state,
                        }
                        for voucher in batch.voucher_ids.sorted("id")
                    ],
                }
            )
        return result

    # ------------------------------------------------------------------
    def _resolve(self, data):
        """Colaborador y diario. Reporta los dos faltantes de una vez."""
        ref = data["external_id"]
        resolver = ReferenceResolver(self.env, self.company)
        collaborator = resolver.resolve(
            "ferommis.collaborator.map",
            data["colaborador_id"],
            data["colaborador_codigo"],
            tipo="colaborador",
            code_of=lambda c: c.codigo,
            domain=[("company_id", "=", self.company.id)],
            unknown_code="VAL_021",
        )
        journal = resolver.resolve(
            "account.journal",
            data["journal_id"],
            data["journal_code"],
            tipo="diario",
            code_of=lambda j: j.code,
            domain=[("company_id", "=", self.company.id)],
            check=self._journal_problem,
        )
        missing = resolver.problems
        if missing:
            code = "VAL_021" if any(m["code"] == "VAL_021" for m in missing) else "VAL_022"
            raise ApiError(
                code,
                _("No se resolvieron %s referencias de catálogo. Ver el detalle.", len(missing)),
                ref=ref,
                details=missing,
            )
        return collaborator, journal

    @staticmethod
    def _journal_problem(journal):
        if journal.type not in ("bank", "cash"):
            return journal.env._("No es diario de banco ni de efectivo")
        if not journal.suspense_account_id:
            return journal.env._("El diario no tiene cuenta transitoria")
        return None

    def _differences(self, batch, data):
        """Campos del payload que no coinciden con el lote ya registrado (BIZ_011)."""
        current = {
            "colaborador_id": batch.collaborator_id.id,
            "colaborador_codigo": batch.collaborator_id.codigo,
            "journal_id": batch.journal_id.id,
            "journal_code": batch.journal_id.code,
            "fecha": batch.date,
            "importe": Decimal(str(batch.amount)).quantize(CENTS),
        }
        return [
            {"campo": key, "registrado": str(value), "recibido": str(data[key])}
            for key, value in current.items()
            if value != data[key]
        ]

    def _default_description(self, collaborator, data):
        _ = self.env._
        name = collaborator.nombre or collaborator.partner_id.name or collaborator.codigo
        if data["periodo_inicio"] and data["periodo_fin"]:
            return _(
                "REEMBOLSO %(name)s %(ini)s AL %(fin)s",
                name=name.upper(),
                ini=data["periodo_inicio"].strftime("%d/%m/%Y"),
                fin=data["periodo_fin"].strftime("%d/%m/%Y"),
            )
        return _("REEMBOLSO %(name)s %(ref)s", name=name.upper(), ref=data["external_id"])
