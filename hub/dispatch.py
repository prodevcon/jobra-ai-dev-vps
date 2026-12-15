"""Pluggable dispatchers for the board hand-over.

A dispatcher receives only (task id, dispatch id, attempt). The receiving side
must claim the dispatch before it may do anything, exactly like a real webhook
receiver. The live T3 adapter lives in live.py.
"""
import secrets

import tasks


class SimulatedDispatcher:
    """In-process stand-in for the dispatcher and agents: no model, no file changes.

    It claims each delivery, binds a synthetic thread and reports a result or an
    approving review, so the full board flow can be exercised without providers.
    """

    def __init__(self, catalog):
        self.catalog = catalog

    def deliver(self, conn, task_id, dispatch_id, attempt):
        """Claim once and simulate the requested action, including any follow-up dispatch."""
        try:
            pending = tasks.claim(conn, self.catalog, task_id, dispatch_id)["pending"]
        except tasks.TaskError:
            return  # duplicate or stale delivery: no work, as a real receiver would do
        action, thread = pending["action"], "sim-" + secrets.token_hex(8)
        follow_up = None
        if action == "start":
            tasks.agent_update(conn, self.catalog, "bind", {"taskId": task_id, "dispatchId": dispatch_id, "threadId": thread})
            follow_up = tasks.agent_update(conn, self.catalog, "result", {
                "taskId": task_id, "dispatchId": dispatch_id, "threadId": thread, "text": "Simulierter Lauf: keine Änderung am Projekt."})
        elif action == "review":
            tasks.agent_update(conn, self.catalog, "bind", {"taskId": task_id, "dispatchId": dispatch_id, "threadId": thread})
            tasks.agent_update(conn, self.catalog, "verdict", {
                "taskId": task_id, "dispatchId": dispatch_id, "threadId": thread, "verdict": "ok", "text": "Simulierte Prüfung ohne Befunde."})
        else:  # message or resume go into the existing work thread
            tasks.agent_update(conn, self.catalog, "sent", {"taskId": task_id, "dispatchId": dispatch_id})
            follow_up = tasks.agent_update(conn, self.catalog, "result", {
                "taskId": task_id, "dispatchId": dispatch_id, "threadId": pending["threadId"], "text": "Simulierte Nacharbeit abgeschlossen."})
        if follow_up:
            tasks.deliver(conn, follow_up, self)


def make_dispatcher(kind, catalog):
    """Return a dispatcher or None (deliveries then fail visibly as not configured)."""
    if kind in ("", "none"):
        return None
    if kind == "simulated":
        return SimulatedDispatcher(catalog)
    raise ValueError("unknown dispatcher " + kind)
