"""Líneas de extracto de la integración. Secciones 5.2 y 7.1 de CLAUDE.md.

La línea del lote es el reembolso pagado al colaborador: −importe en el banco del
lote, contacto = colaborador, y todo el importe en la transitoria del diario (V2).
Ninguna rutina de este módulo borra líneas de extracto existentes.
"""

from odoo import _

from .errors import ApiError


class BankBuilder:

    def __init__(self, env, company):
        self.env = env
        self.company = company

    def create_lot_line(self, batch, journal, partner, date, amount, payment_ref):
        """Crea la línea del lote. `amount` es el importe positivo del payload."""
        self._check_not_registered(batch.external_id)
        # no_retrieve_partner: el contacto lo fija el lote; account_accountant no debe
        # buscarlo por el texto de la línea.
        return (
            self.env["account.bank.statement.line"]
            .with_context(no_retrieve_partner=True)
            .create(
                {
                    "journal_id": journal.id,
                    "company_id": self.company.id,
                    "date": date,
                    "payment_ref": payment_ref,
                    "partner_id": partner.id,
                    "amount": -float(amount),
                    "ferommis_external_ref": batch.external_id,
                    "ferommis_batch_id": batch.id,
                    "ferommis_line_kind": "lote",
                }
            )
        )

    def _check_not_registered(self, ref):
        """Rechaza una referencia que ya tiene línea de extracto. Nunca la borra.

        El servicio de lotes ya devolvió el lote existente si la referencia era de un
        lote; una línea con esa referencia y sin lote solo puede venir de una captura
        o importación ajena, y se deja intacta.
        """
        existing = self.env["account.bank.statement.line"].search(
            [("ferommis_external_ref", "=", ref), ("company_id", "=", self.company.id)],
            limit=1,
        )
        if existing:
            raise ApiError(
                "BIZ_011",
                _(
                    "La referencia %(ref)s ya tiene la línea de extracto %(line)s",
                    ref=ref,
                    line=existing.move_id.name or existing.id,
                ),
                ref=ref,
            )
