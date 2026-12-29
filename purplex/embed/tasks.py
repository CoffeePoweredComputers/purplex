"""Celery tasks of the embed app: sending grades to LTI platforms."""

from celery import shared_task


@shared_task(name="embed.post_lti_grade", ignore_result=True)
def post_lti_grade(grade_id: int) -> None:
    """Send one grade. No Celery retry: the row says when to try again, and
    ``send_due_lti_grades`` does."""
    from purplex.embed.services import lti_grade_service

    lti_grade_service.send_grade(grade_id)


@shared_task(name="embed.send_due_lti_grades", ignore_result=True)
def send_due_lti_grades() -> None:
    """Send the grades that wait for another try or whose task was lost."""
    from purplex.embed.services import lti_grade_service

    lti_grade_service.send_due_grades()
