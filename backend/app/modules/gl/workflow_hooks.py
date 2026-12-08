"""GL registers its workflow completion callback."""
from app.core.context import Ctx
from app.platform.workflow.engine import register_callback


async def _journal_outcome(ctx: Ctx, entity_code: str, entity_id: str, outcome: str) -> None:
    status = {"APPROVED": "APPROVED", "REJECTED": "REJECTED"}.get(outcome)
    if status:
        await ctx.db.exec("UPDATE gl.journal_header SET status = :s WHERE id = :id AND status = 'PENDING_APPROVAL'",
                          s=status, id=entity_id)


register_callback("gl.journal_header", _journal_outcome)
