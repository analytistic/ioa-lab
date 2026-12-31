"""Read-only counters for scheduled owner tasks. No model inputs or answer keys."""


class StudyMonitor:
    def __init__(self):
        self.last = 0
        self.delivered = set()
        self.followed = set()
        self.requests = self.relays = self.replies = 0
        self.chat = self.followups = 0

    def read(self, pub):
        db = pub.db
        # Inbox IDs follow send order. Rebuild once on reopen, then consume only
        # new messages. Exclude creators' own projects and system/tool events.
        hi = db.execute("SELECT coalesce(max(id),0) FROM inbox").fetchone()[0]
        if hi > self.last:
            for task, kind, owner, relayed, after_filing in db.execute(
                """
                SELECT i.task,i.kind,i.src=t.owner,d.child IS NOT NULL,p.processed>s.seq
                FROM inbox i
                JOIN study_dispatch a ON a.task=i.task
                JOIN tasks t ON t.id=i.task
                LEFT JOIN delegates d ON d.child=i.id
                LEFT JOIN study_work s ON s.task=i.task
                LEFT JOIN inbox p ON p.id=i.reply
                WHERE i.id>? AND i.id<=? AND i.kind IN ('request','reply','dialogue','clarify')
                ORDER BY i.id
            """,
                (self.last, hi),
            ):
                if kind == "request":
                    self.requests += 1
                    self.relays += relayed
                elif kind == "reply":
                    self.replies += 1
                else:
                    self.chat += 1
                    if owner and task in self.delivered:
                        self.followed.add(task)
                        self.followups += 1
                    elif kind == "dialogue" and not owner and after_filing:
                        self.delivered.add(task)
            self.last = hi
        opened, filed = db.execute("""
            SELECT (SELECT count(*) FROM study_dispatch),(SELECT count(*) FROM study_work)
        """).fetchone()
        return {
            "day": pub.day or pub.first,
            "days": pub.last,
            "assigned": opened,
            "total": len(pub.cases),
            "unique_tasks": pub.unique_tasks,
            "filed": filed,
            "delivered": len(self.delivered),
            "continued": len(self.followed),
            "followups": self.followups,
            "dialogue": self.chat,
            "requests": self.requests,
            "relays": self.relays,
            "replies": self.replies,
        }
