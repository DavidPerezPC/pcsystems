"""Aplicación de una comprobación contra la línea del lote. Secciones 5.5, 7.2 y 14 de CLAUDE.md.

ESTE MÓDULO NO DECIDE NADA. Qué comprobación pertenece a qué lote lo dice DataPixel
(la URL `/lotes/{lote}/comprobaciones`); aquí solo se ejecuta. Sin heurísticas ni
tolerancias de emparejamiento.
"""

from contextlib import contextmanager

from odoo import _
from odoo.exceptions import UserError

from .errors import ApiError


@contextmanager
def lock_date_guard(ref):
    """La fecha de bloqueo de Odoo rechaza la escritura: se traduce a VAL_004 (pregunta 25)."""
    try:
        yield
    except UserError as error:
        raise ApiError("VAL_004", str(error), ref=ref, field="fecha") from error


class Reconciler:

    def __init__(self, env, batch):
        self.env = env
        self.batch = batch
        self.line = batch.statement_line_id

    def apply_invoice(self, move):
        """Concilia la cuenta por pagar de la factura contra la línea del lote (V3/V12).

        `set_line_bank_statement_line` cambia la transitoria por el apunte de la
        factura y la recrea por el resto. Con importe ≤ pendiente no hace parcial
        (V12); el exceso ya se rechazó con VAL_031 antes de llegar aquí.
        """
        ref = move.ferommis_external_ref
        payable = move.line_ids.filtered(
            lambda line: line.account_id.account_type == "liability_payable"
            and not line.reconciled
        )
        if len(payable) != 1:
            raise ApiError(
                "SRV_001",
                _("La factura %s no tiene exactamente una cuenta por pagar abierta", move.name),
                ref=ref,
            )
        before = self.batch._pending_amount()
        self.line.set_line_bank_statement_line(payable.ids)
        self._restore_suspense_partner()

        if not payable.reconciled:
            raise ApiError(
                "SRV_001",
                _("La factura %s no quedó conciliada contra el lote", move.name),
                ref=ref,
            )
        after = self.batch._pending_amount()
        expected = before - move.amount_total
        if self.batch.currency_id.compare_amounts(after, expected) != 0:
            raise ApiError(
                "SRV_001",
                _("El pendiente quedó en %(after)s y debía quedar en %(expected)s",
                  after=after, expected=expected),
                ref=ref,
            )

    def add_line(self, vals, ref):
        """Agrega a la línea del lote un apunte parcial y deja el resto en la transitoria (V9).

        Vía pública del widget de conciliación: `edit_reconcile_line` sobre la transitoria
        con la cuenta y el importe del apunte; Odoo recrea la transitoria por el resto. No
        se usa `set_account_bank_statement_line`, que además crea reglas de conciliación
        automática. `vals`: account_id, balance, name, partner_id, analytic_distribution,
        product_id y los campos ferommis_*. Devuelve el apunte creado.
        """
        _liquidity, suspense, _other = self.line._seek_for_lines()
        if len(suspense) != 1:
            raise ApiError("SRV_001", _("La línea del lote no tiene una sola transitoria"),
                           ref=ref)
        before = self.line.move_id.line_ids
        with lock_date_guard(ref):
            self.line.edit_reconcile_line(suspense.id, dict(vals, amount_currency=vals["balance"]))
        _liquidity, suspense, _other = self.line._seek_for_lines()
        # Odoo recrea apuntes al editar: el creado es el nuevo con la cuenta y el importe.
        currency = self.batch.currency_id
        created = (self.line.move_id.line_ids - before - suspense).filtered(
            lambda l: l.account_id.id == vals["account_id"]
            and currency.compare_amounts(l.balance, vals["balance"]) == 0
        )
        if len(created) != 1:
            raise ApiError("SRV_001", _("No se pudo agregar el apunte a la línea del lote"),
                           ref=ref)
        self._restore_suspense_partner()
        return created

    def create_deposit(self, journal, date, amount, payment_ref, account, voucher_ref):
        """Línea de extracto del depósito del sobrante: +importe contra 107.01.001 (5.4.1).

        Su transitoria se cambia completa a la cuenta de funcionarios y empleados con
        `edit_reconcile_line`, sin crear reglas de conciliación. Devuelve (línea, apunte 107).
        """
        partner = self.batch.collaborator_id.partner_id
        with lock_date_guard(voucher_ref):
            deposit = (
                self.env["account.bank.statement.line"]
                .with_context(no_retrieve_partner=True)
                .create({
                    "journal_id": journal.id,
                    "company_id": self.batch.company_id.id,
                    "date": date,
                    "payment_ref": payment_ref,
                    "partner_id": partner.id,
                    "amount": float(amount),
                    "ferommis_external_ref": voucher_ref,
                    "ferommis_batch_id": self.batch.id,
                    "ferommis_line_kind": "deposito",
                })
            )
            _liquidity, suspense, _other = deposit._seek_for_lines()
            deposit.edit_reconcile_line(
                suspense.id, {"account_id": account.id, "partner_id": partner.id}
            )
        line = deposit.move_id.line_ids.filtered(lambda l: l.account_id == account)
        return deposit, line

    def _restore_suspense_partner(self):
        """La transitoria recreada queda sin contacto y Odoo le pone el del proveedor.

        El resto pendiente es del colaborador: se le regresa (5.2, V12).
        """
        _liquidity, suspense, _other = self.line._seek_for_lines()
        partner = self.batch.collaborator_id.partner_id
        wrong = suspense.filtered(lambda line: line.partner_id != partner)
        if wrong:
            wrong.with_context(skip_readonly_check=True).partner_id = partner
