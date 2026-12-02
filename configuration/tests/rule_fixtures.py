def install_test_rules(sender, using, **kwargs):
    # TransactionTestCase flushes migration data, and the lightweight SQLite
    # settings use syncdb. Reinstall only the three fixtures on a test database.
    from importlib import import_module
    from django.db import connections
    from configuration.models import FunctionalRule
    conn = connections[using]
    with conn.cursor() as cursor:
        columns = conn.introspection.get_table_description(cursor, FunctionalRule._meta.db_table)
    if 'origin' not in {col.name for col in columns}:
        return
    initial = import_module('configuration.migrations.0004_point_rules').INITIAL
    for key, name, amount in initial:
        if not FunctionalRule.objects.using(using).filter(key=key).exists():
            FunctionalRule.objects.using(using).create(key=key, name=name, value=amount, value_type='integer',
                origin='migration', change_reason='Test database initialization.')
