"""Shared operational writers, exclusive center closure, until transaction commit."""
from contextlib import contextmanager

from django.db import connection, transaction


@contextmanager
def center_transaction(*, exclusive=False):
    with transaction.atomic():
        if connection.vendor == 'postgresql':
            function = 'pg_advisory_xact_lock' if exclusive else 'pg_advisory_xact_lock_shared'
            with connection.cursor() as cursor:
                cursor.execute(f'SELECT {function}(%s, %s)', [817238, 1])
        yield
