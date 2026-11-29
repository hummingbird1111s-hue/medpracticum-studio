import secrets
from decimal import Decimal

from django.db import IntegrityError, transaction

from .models import Ambassador, AmbassadorEarning

_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'   # no I, O, 0, 1 (visual confusion)


def _generate_code():
    return 'AMB-' + ''.join(secrets.choice(_ALPHABET) for _ in range(6))


@transaction.atomic
def mark_as_ambassador(user, created_by=None):
    """
    Create an Ambassador record for `user`.
    Idempotent — returns (ambassador, was_created).
    """
    try:
        return user.ambassador_profile, False
    except Ambassador.DoesNotExist:
        pass

    for _ in range(10):
        code = _generate_code()
        if Ambassador.objects.filter(referral_code=code).exists():
            continue
        try:
            amb = Ambassador.objects.create(
                user=user,
                referral_code=code,
                created_by=created_by,
            )
            return amb, True
        except IntegrityError:
            continue

    raise RuntimeError(
        f'Could not generate unique ambassador code after 10 attempts for user {user.pk}'
    )


def record_earning(ambassador, amount, reason, referral=None, note=''):
    """Atomically record an earning and bump the ambassador's running total."""
    amount = Decimal(amount)
    with transaction.atomic():
        earning = AmbassadorEarning.objects.create(
            ambassador=ambassador,
            referral=referral,
            amount=amount,
            reason=reason,
            note=note,
        )
        ambassador.total_earnings = (ambassador.total_earnings or Decimal('0')) + amount
        ambassador.save(update_fields=['total_earnings'])
    return earning