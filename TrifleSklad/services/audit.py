from typing import List, Tuple

import reflex as rx

from TrifleSklad.audit import get_audit_history, parse_changes
from TrifleSklad.audit.labels import ACTION_LABELS
from TrifleSklad.dao.user import UserDao

# (id запису audit_log, дата, ПІБ актора, підпис дії, короткий підсумок,
#  деталізація, причина коригування)
# деталізація — [(підпис поля, було, стало), ...], див. BaseAuditAction.describe_rows.
# причина — заповнена лише для повного редагування руху ТМЦ, інакше "".
HistoryRow = Tuple[int, str, str, str, str, List[Tuple[str, str, str]], str]


class AuditService:
    def history_for(self, table_name: str, record_id) -> List[HistoryRow]:
        try:
            with rx.session() as session:
                logs = get_audit_history(session, table_name, record_id)
                rows: List[HistoryRow] = []
                for log in logs:
                    try:
                        action_obj = parse_changes(log)
                    except (KeyError, ValueError):
                        # Немає зареєстрованого класу дії (напр. застарілий запис) — пропускаємо.
                        continue
                    actor_fio = UserDao.get_fio(log.id_user, session) or log.id_user
                    rows.append((
                        log.id,
                        log.created_at.strftime("%d.%m.%Y %H:%M"),
                        actor_fio,
                        ACTION_LABELS.get(log.action, log.action),
                        action_obj.summary_text(),
                        action_obj.describe_rows(),
                        action_obj.reason,
                    ))
                return rows
        except Exception as e:
            print(f"[AuditService][history_for][ERROR] {e}")
            raise

    def history_page(
        self,
        table_name: str,
        record_id,
        limit: int = 5,
        offset: int = 0,
    ) -> Tuple[List[HistoryRow], int, bool]:
        try:
            with rx.session() as session:
                rows: List[HistoryRow] = []
                raw_offset = max(0, offset)
                next_offset = raw_offset
                has_more = False
                batch_size = max(limit + 1, 6)

                while True:
                    logs = get_audit_history(
                        session, table_name, record_id, limit=batch_size, offset=raw_offset
                    )
                    if not logs:
                        break
                    for i, log in enumerate(logs):
                        try:
                            action_obj = parse_changes(log)
                        except (KeyError, ValueError):
                            if len(rows) < limit:
                                next_offset = raw_offset + i + 1
                            continue
                        if len(rows) < limit:
                            actor_fio = UserDao.get_fio(log.id_user, session) or log.id_user
                            rows.append((
                                log.id,
                                log.created_at.strftime("%d.%m.%Y %H:%M"),
                                actor_fio,
                                ACTION_LABELS.get(log.action, log.action),
                                action_obj.summary_text(),
                                action_obj.describe_rows(),
                                action_obj.reason,
                            ))
                            next_offset = raw_offset + i + 1
                        else:
                            has_more = True
                            break
                    if has_more or len(logs) < batch_size:
                        break
                    raw_offset += len(logs)

                return rows, next_offset, has_more
        except Exception as e:
            print(f"[AuditService][history_page][ERROR] {e}")
            raise
