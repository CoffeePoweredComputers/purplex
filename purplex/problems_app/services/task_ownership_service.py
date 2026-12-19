"""Who started a submission task, so only they can stream its results.

The submit view caches the submission context under the request id (which is
also the Celery task id) before it queues anything, and the pipeline later
records the task id on the Submission row. The SSE views use the owner to
refuse streams of other users' tasks.
"""

from django.core.cache import cache

from purplex.submissions.repositories import SubmissionRepository

# Seconds the submit view keeps a submission's context in the cache.
SUBMISSION_CONTEXT_TIMEOUT = 7200


def submission_context_key(request_id: str) -> str:
    """Cache key of the context the submit view stores for a submission."""
    return f"submission:context:{request_id}"


def task_owner_id(task_id: str) -> int | None:
    """The id of the user whose submission ``task_id`` processes, or None.

    The cached context answers while it lasts (two hours); after that the
    Submission row's ``celery_task_id`` does.
    """
    context = cache.get(submission_context_key(task_id))
    if isinstance(context, dict) and context.get("user_id") is not None:
        return context["user_id"]
    return SubmissionRepository.get_user_id_by_celery_task_id(task_id)


def user_owns_task(user, task_id: str) -> bool:
    """Whether ``user`` started the submission that ``task_id`` processes."""
    owner_id = task_owner_id(task_id)
    return owner_id is not None and owner_id == user.id
