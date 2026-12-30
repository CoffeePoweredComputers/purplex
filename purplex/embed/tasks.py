"""Celery tasks of the embed app: sending grades to LTI platforms."""

from celery import shared_task

from purplex.embed.services import lti_grade_service


@shared_task(
    name="embed.send_lti_grades",
    ignore_result=True,
    # Only a platform that sends an answer byte by byte gets near it. The soft
    # limit may not be longer; the gevent pool does not know it.
    time_limit=lti_grade_service.SENDER_TIME_LIMIT,
    soft_time_limit=lti_grade_service.SENDER_TIME_LIMIT,
)
def send_lti_grades(registration_id: int, even_if_paused: bool = False) -> None:
    """Send the due grades of one platform. No Celery retry: each grade says
    when to try it again, and ``send_due_lti_grades`` does."""
    lti_grade_service.send_grades(registration_id, even_if_paused=even_if_paused)


@shared_task(name="embed.send_due_lti_grades", ignore_result=True)
def send_due_lti_grades() -> None:
    """Send the grades that wait for another try or whose task was lost."""
    lti_grade_service.send_due_grades()
