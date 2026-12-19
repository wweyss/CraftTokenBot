"""RUB-only settlement rules. Immutable transitions, no provider or wallet side effects.

Caller must authenticate events, persist the state and wallet delta together
under a user lock and enforce unique processor payment IDs across users.
Do not feed Stars or existing unallocated wallet balances to this module.
"""
from dataclasses import dataclass, replace
from types import MappingProxyType


@dataclass(frozen=True)
class Package:
    kopecks: int
    base: int
    bonus: int


PACKAGES = MappingProxyType({
    "start": Package(19900, 350, 0),
    "optimal": Package(49900, 900, 50),
    "pro": Package(99000, 1800, 150),
    "studio": Package(249000, 4500, 500),
})


def positive(n):
    if type(n) is not int or n <= 0:
        raise ValueError("positive integer required")


@dataclass(frozen=True)
class Lot:
    payment: str
    package: Package
    spent: int = 0
    returned: int = 0
    pending: int = 0

    def __post_init__(self):
        if not isinstance(self.payment, str) or not self.payment.strip():
            raise ValueError("missing payment")
        if any(type(n) is not int or n < 0 for n in (self.spent, self.returned, self.pending)) or self.free < 0:
            raise ValueError("invalid lot")

    @property
    def free(self):
        return self.package.base - self.spent - self.returned - self.pending

    @property
    def earned(self):
        return self.package.bonus * self.spent // self.package.base

    def refund_total(self, units):
        # Cumulative integer rounding, ties upwards.
        n = self.package.base
        return (2 * units * self.package.kopecks + n) // (2 * n)


@dataclass(frozen=True)
class Entry:
    key: str
    kind: str
    parts: tuple
    bonus: int = 0
    kopecks: int = 0
    state: str = "done"


@dataclass(frozen=True)
class Account:
    # Append only in confirmed purchase order under the wallet lock.
    lots: tuple = ()
    entries: tuple = ()

    def prior(self, key):
        if not isinstance(key, str) or not key.strip():
            raise ValueError("missing idempotency key")
        return next((e for e in self.entries if e.key == key), None)

    def purchase(self, payment, code, amount, currency):
        positive(amount)
        p = PACKAGES.get(code)
        if currency != "RUB" or not p or amount != p.kopecks:
            raise ValueError("payment mismatch")
        for lot in self.lots:
            if lot.payment == payment:
                if lot.package != p:
                    raise ValueError("payment conflict")
                return self, 0
        return replace(self, lots=self.lots + (Lot(payment, p),)), p.base

    def capture(self, key, paid):
        """Pass only finally captured paid RUB units. Return newly earned bonus."""
        positive(paid)
        old = self.prior(key)
        if old:
            if old.kind != "capture" or sum(n for _, n in old.parts) != paid:
                raise ValueError("capture conflict")
            return self, 0
        lots, parts, bonus = list(self.lots), [], 0
        for i, lot in enumerate(lots):
            take = min(paid, lot.free)
            if take:
                lots[i] = replace(lot, spent=lot.spent + take)
                bonus += lots[i].earned - lot.earned
                parts.append((lot.payment, take))
                paid -= take
            if not paid:
                break
        if paid:
            raise ValueError("insufficient funds")
        event = Entry(key, "capture", tuple(parts), bonus)
        return Account(tuple(lots), self.entries + (event,)), bonus

    def request_refund(self, key, payment, units):
        """Reserve one lot. Return a new processor instruction once per key."""
        positive(units)
        old = self.prior(key)
        parts = ((payment, units),)
        if old:
            if old.kind != "refund" or old.parts != parts:
                raise ValueError("refund conflict")
            return self, None
        lots = list(self.lots)
        for i, lot in enumerate(lots):
            if lot.payment == payment:
                if lot.pending or units > lot.free:
                    raise ValueError("busy or insufficient")
                amount = lot.refund_total(lot.returned + units) - lot.refund_total(lot.returned)
                event = Entry(key, "refund", parts, kopecks=amount, state="pending")
                lots[i] = replace(lot, pending=units)
                return Account(tuple(lots), self.entries + (event,)), event
        raise ValueError("unknown payment")

    def reconcile(self, key, payment, kopecks, status):
        positive(kopecks)
        event = self.prior(key)
        if not event or event.kind != "refund" or event.parts[0][0] != payment or event.kopecks != kopecks:
            raise ValueError("refund mismatch")
        if status not in ("unknown", "succeeded", "failed"):
            raise ValueError("invalid status")
        if status == "unknown" or event.state == status:
            return self
        if event.state != "pending":
            raise ValueError("conflicting final result")
        lots = list(self.lots)
        i = next(i for i, lot in enumerate(lots) if lot.payment == payment)
        lot = lots[i]
        if lot.pending != event.parts[0][1]:
            raise ValueError("reservation mismatch")
        units = lot.pending if status == "succeeded" else 0
        lots[i] = replace(lot, pending=0, returned=lot.returned + units)
        return Account(tuple(lots), tuple(replace(e, state=status) if e.key == key else e for e in self.entries))
