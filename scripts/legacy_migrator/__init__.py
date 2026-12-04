"""Модуль перенесення даних зі старого PostgreSQL-складу у TrifleSklad (TS-55)."""

from scripts.legacy_migrator.migrator import AUDIT_SUMMARY_AUTO_MIGRATION, MigrationReport, run_migration
from scripts.legacy_migrator.rates import NbuRatesProvider
from scripts.legacy_migrator.source import LegacySnapshot, PgSourceReader, SqlDumpSourceReader

__all__ = [
    "AUDIT_SUMMARY_AUTO_MIGRATION",
    "LegacySnapshot",
    "MigrationReport",
    "NbuRatesProvider",
    "PgSourceReader",
    "SqlDumpSourceReader",
    "run_migration",
]
