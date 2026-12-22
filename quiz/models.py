import json
import re

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import (
    MaxValueValidator,
    validate_comma_separated_integer_list,
)
from django.db import models
from django.db.models import Q
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from django.dispatch import receiver
from model_utils.managers import InheritanceManager

from course.models import Course
from core.utils import unique_slug_generator

CHOICE_ORDER_OPTIONS = (
    ("content", _("Content")),
    ("random", _("Random")),
    ("none", _("None")),
)

CATEGORY_OPTIONS = (
    ("assignment", _("Assignment")),
    ("exam", _("Exam")),
    ("practice", _("Practice Quiz")),
)


class QuizManager(models.Manager):
    def search(self, query=None):
        queryset = self.get_queryset()
        if query:
            or_lookup = (
                Q(title__icontains=query)
                | Q(description__icontains=query)
                | Q(category__icontains=query)
                | Q(slug__icontains=query)
            )
            queryset = queryset.filter(or_lookup).distinct()
        return queryset


class Quiz(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    title = models.CharField(verbose_name=_("Title"), max_length=60)
    slug = models.SlugField(unique=True, blank=True)
    description = models.TextField(
        verbose_name=_("Description"),
        blank=True,
        help_text=_("A detailed description of the quiz"),
    )
    category = models.CharField(max_length=20, choices=CATEGORY_OPTIONS, blank=True)
    random_order = models.BooleanField(
        default=False,
        verbose_name=_("Random Order"),
        help_text=_("Display the questions in a random order or as they are set?"),
    )
    answers_at_end = models.BooleanField(
        default=False,
        verbose_name=_("Answers at end"),
        help_text=_(
            "Correct answer is NOT shown after question. Answers displayed at the end."
        ),
    )
    exam_paper = models.BooleanField(
        default=False,
        verbose_name=_("Exam Paper"),
        help_text=_(
            "If yes, the result of each attempt by a user will be stored. Necessary for marking."
        ),
    )
    single_attempt = models.BooleanField(
        default=False,
        verbose_name=_("Single Attempt"),
        help_text=_("If yes, only one attempt by a user will be permitted."),
    )
    max_attempts = models.PositiveSmallIntegerField(
        default=1,
        verbose_name=_("Max Attempts"),
        help_text=_(
            "Maximum number of attempts a student can make. "
            "When more than 1, the highest score is recorded for reports."
        ),
        choices=[
            (1, _("1 attempt (default)")),
            (2, _("2 attempts")),
            (3, _("3 attempts")),
            (4, _("4 attempts")),
            (5, _("5 attempts")),
        ],
    )
    pass_mark = models.SmallIntegerField(
        default=50,
        verbose_name=_("Pass Mark"),
        validators=[MaxValueValidator(100)],
        help_text=_("Percentage required to pass exam."),
    )
    draft = models.BooleanField(
        default=False,
        verbose_name=_("Draft"),
        help_text=_(
            "If yes, the quiz is not displayed in the quiz list and can only be taken by users who can edit quizzes."
        ),
    )
    
    # Scheduling and availability
    available_from = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Available From"),
        help_text=_("Quiz becomes available to students at this date/time")
    )
    available_until = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Available Until"),
        help_text=_("Quiz is no longer available after this date/time")
    )
    
    # Time limits
    time_limit_minutes = models.IntegerField(
        null=True,
        blank=True,
        verbose_name=_("Time Limit (minutes)"),
        help_text=_("Time limit in minutes for completing the quiz. Leave blank for unlimited time.")
    )
    
    # Answer display options
    allow_review_after_submission = models.BooleanField(
        default=True,
        verbose_name=_("Allow Review After Submission"),
        help_text=_("Students can review their answers after submitting")
    )
    show_correct_answers_after = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Show Correct Answers After"),
        help_text=_("Correct answers will be visible after this date/time")
    )
    
    timestamp = models.DateTimeField(auto_now=True)

    objects = QuizManager()

    class Meta:
        verbose_name = _("Quiz")
        verbose_name_plural = _("Quizzes")

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.single_attempt:
            self.exam_paper = True
            self.max_attempts = 1

        if self.max_attempts < 1:
            raise ValidationError(_("Maximum attempts must be at least one."))

        if self.time_limit_minutes is not None and self.time_limit_minutes <= 0:
            raise ValidationError(_("Time limit must be greater than zero minutes."))

        if not (0 <= self.pass_mark <= 100):
            raise ValidationError(_("Pass mark must be between 0 and 100."))

        if self.available_from and self.available_until and self.available_until <= self.available_from:
            raise ValidationError(_("Close date must be after the open date."))

        if (
            self.show_correct_answers_after
            and self.available_until
            and self.show_correct_answers_after < self.available_until
        ):
            raise ValidationError(
                _("Correct answers cannot be revealed before the quiz closes.")
            )

        if self.single_attempt and kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {
                "single_attempt", "exam_paper", "max_attempts"
            }

        super().save(*args, **kwargs)

    def allows_multiple_attempts(self):
        return not self.single_attempt and self.max_attempts > 1

    def get_best_score_for_user(self, user):
        """Return the best scoring completed sitting for this user."""
        sittings = Sitting.objects.filter(
            user=user, quiz=self, complete=True
        ).order_by("-current_score", "-end", "-pk")
        return sittings.first()

    def get_questions(self):
        return self.question_set.all().select_subclasses()

    @property
    def get_max_score(self):
        return self.get_questions().count()

    def get_absolute_url(self):
        return reverse("quiz_index", kwargs={"slug": self.course.slug})
    
    def is_available(self, for_user=None):
        """Check if quiz is currently available"""
        current_time = now()
        
        # Check if not yet available
        if self.available_from and current_time < self.available_from:
            return False
        
        # Check if expired
        if self.available_until and current_time >= self.available_until:
            return False
        
        return True
    
    def is_expired(self):
        """Check if quiz has expired"""
        if self.available_until:
            return now() >= self.available_until
        return False

    def can_show_correct_answers(self, at=None):
        """Whether students may see the answer key at the supplied time."""
        current_time = at or now()
        if self.show_correct_answers_after:
            return current_time >= self.show_correct_answers_after
        return self.allow_review_after_submission
    
    def time_until_available(self):
        """Get time until quiz becomes available"""
        if self.available_from and now() < self.available_from:
            return self.available_from - now()
        return None
    
    def time_until_expires(self):
        """Get time until quiz expires"""
        if self.available_until and now() < self.available_until:
            return self.available_until - now()
        return None


@receiver(pre_save, sender=Quiz)
def quiz_pre_save_receiver(sender, instance, **kwargs):
    if not instance.slug:
        instance.slug = unique_slug_generator(instance)


class ProgressManager(models.Manager):
    def new_progress(self, user):
        new_progress = self.create(user=user, score="")
        return new_progress


class Progress(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, verbose_name=_("User"), on_delete=models.CASCADE
    )
    score = models.CharField(
        max_length=1024,
        verbose_name=_("Score"),
        validators=[validate_comma_separated_integer_list],
    )

    objects = ProgressManager()

    class Meta:
        verbose_name = _("User Progress")
        verbose_name_plural = _("User progress records")

    def list_all_cat_scores(self):
        return {}  # Implement as needed

    def update_score(self, question, score_to_add=0, possible_to_add=0):
        if not isinstance(score_to_add, int) or not isinstance(possible_to_add, int):
            return _("Error"), _("Invalid score values.")

        to_find = re.escape(str(question.quiz)) + r",(?P<score>\d+),(?P<possible>\d+),"
        match = re.search(to_find, self.score, re.IGNORECASE)

        if match:
            updated_score = int(match.group("score")) + abs(score_to_add)
            updated_possible = int(match.group("possible")) + abs(possible_to_add)
            new_score = ",".join(
                [str(question.quiz), str(updated_score), str(updated_possible), ""]
            )
            self.score = self.score.replace(match.group(), new_score)
            self.save()
        else:
            self.score += ",".join(
                [str(question.quiz), str(score_to_add), str(possible_to_add), ""]
            )
            self.save()

    def show_exams(self):
        if self.user.is_superuser:
            return Sitting.objects.filter(complete=True).order_by("-end")
        else:
            return Sitting.objects.filter(user=self.user, complete=True).order_by(
                "-end"
            )


class SittingManager(models.Manager):
    def new_sitting(self, user, quiz, course):
        if quiz.random_order:
            question_set = quiz.question_set.all().select_subclasses().order_by("?")
        else:
            question_set = quiz.question_set.all().select_subclasses()

        question_ids = [item.id for item in question_set]
        if not question_ids:
            raise ImproperlyConfigured(
                _(
                    "Question set of the quiz is empty. Please configure questions properly."
                )
            )

        questions = ",".join(map(str, question_ids)) + ","

        # Determine which attempt number this is
        prior_attempts = self.filter(
            user=user, quiz=quiz, course=course, complete=True
        ).count()
        attempt_number = prior_attempts + 1

        # Initialize time_remaining_seconds if quiz is timed
        initial_time_remaining = None
        if quiz.time_limit_minutes:
            initial_time_remaining = quiz.time_limit_minutes * 60

        new_sitting = self.create(
            user=user,
            quiz=quiz,
            course=course,
            question_order=questions,
            question_list=questions,
            incorrect_questions="",
            current_score=0,
            complete=False,
            user_answers="{}",
            attempt_number=attempt_number,
            time_remaining_seconds=initial_time_remaining,
        )
        return new_sitting

    def user_sitting(self, user, quiz, course):
        if not user.is_student:
            return False

        # Resume an in-progress attempt before enforcing the completed-attempt
        # limit. Starting an attempt does not consume an attempt until it ends.
        open_sitting = self.filter(
            user=user, quiz=quiz, course=course, complete=False
        ).order_by("start", "pk").first()
        if open_sitting:
            return open_sitting

        completed_count = self.filter(
            user=user, quiz=quiz, course=course, complete=True
        ).count()

        attempt_limit = 1 if quiz.single_attempt else quiz.max_attempts
        if completed_count >= attempt_limit:
            return False

        return self.new_sitting(user, quiz, course)


class Sitting(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("User"), on_delete=models.CASCADE
    )
    quiz = models.ForeignKey(Quiz, verbose_name=_("Quiz"), on_delete=models.CASCADE)
    course = models.ForeignKey(
        Course, verbose_name=_("Course"), on_delete=models.CASCADE
    )
    question_order = models.CharField(
        max_length=1024,
        verbose_name=_("Question Order"),
        validators=[validate_comma_separated_integer_list],
    )
    question_list = models.CharField(
        max_length=1024,
        verbose_name=_("Question List"),
        validators=[validate_comma_separated_integer_list],
    )
    incorrect_questions = models.CharField(
        max_length=1024,
        blank=True,
        verbose_name=_("Incorrect questions"),
        validators=[validate_comma_separated_integer_list],
    )
    current_score = models.IntegerField(verbose_name=_("Current Score"))
    complete = models.BooleanField(default=False, verbose_name=_("Complete"))
    user_answers = models.TextField(
        blank=True, default="{}", verbose_name=_("User Answers")
    )
    start = models.DateTimeField(auto_now_add=True, verbose_name=_("Start"))
    end = models.DateTimeField(null=True, blank=True, verbose_name=_("End"))
    attempt_number = models.PositiveSmallIntegerField(
        default=1,
        verbose_name=_("Attempt Number"),
        help_text=_("Which attempt number this sitting represents")
    )
    
    # Time tracking for timed quizzes
    time_started = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Time Started")
    )
    time_remaining_seconds = models.IntegerField(
        null=True,
        blank=True,
        verbose_name=_("Time Remaining (seconds)"),
        help_text=_("Remaining time in seconds for timed quizzes")
    )
    auto_submit_on_timeout = models.BooleanField(
        default=True,
        verbose_name=_("Auto Submit on Timeout"),
        help_text=_("Automatically submit when time expires")
    )

    objects = SittingManager()

    class Meta:
        permissions = (("view_sittings", _("Can see completed exams.")),)

    def get_first_question(self):
        """Get the first unanswered question"""
        if not self.question_list:
            return False
        first_question_id = int(self.question_list.split(",", 1)[0])
        return Question.objects.get_subclass(id=first_question_id)

    def remove_first_question(self):
        """Remove first question from the list (after answering)"""
        if not self.question_list:
            return
        _, remaining_questions = self.question_list.split(",", 1)
        self.question_list = remaining_questions
        self.save()
    
    def get_question_by_position(self, position):
        """Get question at specific position (0-indexed)"""
        question_ids = self._question_ids()
        if 0 <= position < len(question_ids):
            return Question.objects.get_subclass(id=question_ids[position])
        return None
    
    def get_current_position(self):
        """Get current question position (0-indexed)"""
        answered = self.get_answered_questions()
        return len(answered)
    
    def get_next_question(self):
        """Get next question in sequence"""
        current_pos = self.get_current_position()
        return self.get_question_by_position(current_pos)
    
    def has_next_question(self):
        """Check if there are more questions"""
        return bool(self.question_list)
    
    def get_answered_questions(self):
        """Get list of question IDs that have been answered"""
        import json
        try:
            answers = json.loads(self.user_answers)
            return [int(qid) for qid in answers.keys()]
        except (ValueError, json.JSONDecodeError):
            return []
    
    def get_total_questions(self):
        """Get total number of questions in quiz"""
        return len(self._question_ids())

    def add_to_score(self, points):
        self.current_score += int(points)
        self.save()

    @property
    def get_current_score(self):
        return self.current_score

    def _question_ids(self):
        return [int(q) for q in self.question_order.split(",") if q]

    @property
    def get_percent_correct(self):
        total_questions = len(self._question_ids())
        if total_questions == 0:
            return 0
        percent = (self.current_score / total_questions) * 100
        return min(max(int(round(percent)), 0), 100)

    def mark_quiz_complete(self):
        if self.complete:
            return
        self.complete = True
        self.end = now()
        self.save()
    
    def is_time_expired(self):
        """Check if the quiz time limit has been exceeded"""
        if not self.quiz.time_limit_minutes:
            return False
        
        if self.complete:
            return False
        
        time_elapsed = self.get_time_elapsed()
        time_limit_seconds = self.quiz.time_limit_minutes * 60
        
        return time_elapsed >= time_limit_seconds
    
    def get_time_elapsed(self):
        """Get time elapsed in seconds since quiz started"""
        if self.complete and self.end:
            return (self.end - self.time_started).total_seconds()
        return (now() - self.time_started).total_seconds()
    
    def get_time_remaining(self):
        """Get remaining time in seconds for timed quizzes"""
        if not self.quiz.time_limit_minutes:
            return None
        
        time_limit_seconds = self.quiz.time_limit_minutes * 60
        time_elapsed = self.get_time_elapsed()
        remaining = time_limit_seconds - time_elapsed
        
        return max(0, int(remaining))

    def add_incorrect_question(self, question):
        incorrect_ids = self.get_incorrect_questions
        if question.id in incorrect_ids:
            return
        incorrect_ids.append(question.id)
        self.incorrect_questions = ",".join(map(str, incorrect_ids)) + ","
        if self.complete:
            self.add_to_score(-1)
        self.save()

    @property
    def get_incorrect_questions(self):
        return [int(q) for q in self.incorrect_questions.split(",") if q]

    def remove_incorrect_question(self, question):
        incorrect_ids = self.get_incorrect_questions
        if question.id in incorrect_ids:
            incorrect_ids.remove(question.id)
            self.incorrect_questions = ",".join(map(str, incorrect_ids)) + ","
            self.add_to_score(1)
            self.save()

    @property
    def check_if_passed(self):
        return self.get_percent_correct >= self.quiz.pass_mark

    @property
    def result_message(self):
        if self.check_if_passed:
            return _("You have passed this quiz, congratulations!")
        else:
            return _("You failed this quiz, try again.")

    def add_user_answer(self, question, guess):
        user_answers = json.loads(self.user_answers)
        user_answers[str(question.id)] = guess
        self.user_answers = json.dumps(user_answers)
        self.save()

    def get_questions(self, with_answers=False):
        question_ids = self._question_ids()
        questions = sorted(
            self.quiz.question_set.filter(id__in=question_ids).select_subclasses(),
            key=lambda q: question_ids.index(q.id),
        )
        if with_answers:
            user_answers = json.loads(self.user_answers)
            incorrect_ids = set(self.get_incorrect_questions)
            for question in questions:
                question.user_answer = user_answers.get(str(question.id))
                question.has_user_answer = str(question.id) in user_answers
                question.is_answer_correct = (
                    question.has_user_answer and question.id not in incorrect_ids
                )
                if isinstance(question, MCQuestion):
                    correct_choice = question.get_choices().filter(correct=True).first()
                    question.correct_choice = (
                        str(correct_choice.id) if correct_choice else None
                    )
                elif isinstance(question, TrueFalseQuestion):
                    question.correct_choice = "1" if question.correct_answer else "0"
                else:
                    question.correct_choice = None
        return questions

    @property
    def questions_with_user_answers(self):
        return {q: q.user_answer for q in self.get_questions(with_answers=True)}

    @property
    def get_max_score(self):
        return len(self._question_ids())

    def progress(self):
        answered = len(json.loads(self.user_answers))
        total = self.get_max_score
        return answered, total


class Question(models.Model):
    quiz = models.ManyToManyField(Quiz, verbose_name=_("Quiz"), blank=True)
    figure = models.ImageField(
        upload_to="uploads/%Y/%m/%d",
        blank=True,
        verbose_name=_("Figure"),
        help_text=_("Add an image for the question if necessary."),
    )
    content = models.CharField(
        max_length=1000,
        help_text=_("Enter the question text that you want displayed"),
        verbose_name=_("Question"),
    )
    explanation = models.TextField(
        max_length=2000,
        blank=True,
        help_text=_("Explanation to be shown after the question has been answered."),
        verbose_name=_("Explanation"),
    )

    objects = InheritanceManager()

    class Meta:
        verbose_name = _("Question")
        verbose_name_plural = _("Questions")

    def __str__(self):
        return self.content


class MCQuestion(Question):
    choice_order = models.CharField(
        max_length=30,
        choices=CHOICE_ORDER_OPTIONS,
        blank=True,
        help_text=_(
            "The order in which multiple-choice options are displayed to the user"
        ),
        verbose_name=_("Choice Order"),
    )

    class Meta:
        verbose_name = _("Multiple Choice Question")
        verbose_name_plural = _("Multiple Choice Questions")

    def check_if_correct(self, guess):
        try:
            answer = Choice.objects.get(id=int(guess))
            return answer.correct
        except (Choice.DoesNotExist, ValueError):
            return False

    def order_choices(self, queryset):
        if self.choice_order == "content":
            return queryset.order_by("choice_text")
        elif self.choice_order == "random":
            return queryset.order_by("?")
        else:
            return queryset

    def get_choices(self):
        return self.order_choices(Choice.objects.filter(question=self))

    def get_choices_list(self):
        return [(choice.id, choice.choice_text) for choice in self.get_choices()]

    def answer_choice_to_string(self, guess):
        try:
            return Choice.objects.get(id=int(guess)).choice_text
        except (Choice.DoesNotExist, ValueError):
            return ""


class Choice(models.Model):
    question = models.ForeignKey(
        MCQuestion, verbose_name=_("Question"), on_delete=models.CASCADE
    )
    choice_text = models.CharField(
        max_length=1000,
        help_text=_("Enter the choice text that you want displayed"),
        verbose_name=_("Content"),
    )
    correct = models.BooleanField(
        default=False,
        help_text=_("Is this a correct answer?"),
        verbose_name=_("Correct"),
    )

    class Meta:
        verbose_name = _("Choice")
        verbose_name_plural = _("Choices")

    def __str__(self):
        return self.choice_text


class EssayQuestion(Question):
    class Meta:
        verbose_name = _("Essay Style Question")
        verbose_name_plural = _("Essay Style Questions")

    def check_if_correct(self, guess):
        return False  # Needs manual grading

    def get_answers(self):
        return False

    def get_answers_list(self):
        return False

    def answer_choice_to_string(self, guess):
        return str(guess)


class TrueFalseQuestion(Question):
    """True or False question type"""
    correct_answer = models.BooleanField(
        help_text=_("Is the correct answer True or False?"),
        verbose_name=_("Correct Answer")
    )

    class Meta:
        verbose_name = _("True/False Question")
        verbose_name_plural = _("True/False Questions")

    def check_if_correct(self, guess):
        try:
            return bool(int(guess)) == self.correct_answer
        except (ValueError, TypeError):
            return False

    def get_choices(self):
        return [(1, _("True")), (0, _("False"))]

    def get_choices_list(self):
        return self.get_choices()

    def answer_choice_to_string(self, guess):
        try:
            return _("True") if int(guess) == 1 else _("False")
        except (ValueError, TypeError):
            return ""


class FillInTheBlankQuestion(Question):
    """Fill in the blank question type"""
    correct_answer = models.CharField(
        max_length=200,
        help_text=_("The correct answer text"),
        verbose_name=_("Correct Answer")
    )
    case_sensitive = models.BooleanField(
        default=False,
        help_text=_("Should the answer be case-sensitive?"),
        verbose_name=_("Case Sensitive")
    )

    class Meta:
        verbose_name = _("Fill in the Blank Question")
        verbose_name_plural = _("Fill in the Blank Questions")

    def check_if_correct(self, guess):
        if not guess:
            return False
        if self.case_sensitive:
            return str(guess).strip() == self.correct_answer.strip()
        else:
            return str(guess).strip().lower() == self.correct_answer.strip().lower()

    def get_answers(self):
        return self.correct_answer

    def get_answers_list(self):
        return [self.correct_answer]

    def answer_choice_to_string(self, guess):
        return str(guess) if guess else ""


class Assignment(models.Model):
    """Assignment/Homework model for file-based assignments"""
    quiz = models.ForeignKey(
        Quiz,
        on_delete=models.CASCADE,
        verbose_name=_("Quiz"),
        related_name="assignments"
    )
    title = models.CharField(
        max_length=200,
        verbose_name=_("Title"),
        help_text=_("Assignment title")
    )
    description = models.TextField(
        verbose_name=_("Description"),
        help_text=_("Assignment instructions and requirements")
    )
    file = models.FileField(
        upload_to='assignments/%Y/%m/%d/',
        blank=True,
        null=True,
        verbose_name=_("Assignment File"),
        help_text=_("Optional: Upload assignment document (PDF, DOCX, etc.)")
    )
    due_date = models.DateTimeField(
        verbose_name=_("Due Date"),
        help_text=_("Submission deadline")
    )
    max_score = models.IntegerField(
        default=100,
        verbose_name=_("Maximum Score"),
        help_text=_("Maximum points for this assignment")
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Assignment")
        verbose_name_plural = _("Assignments")
        ordering = ['-due_date']

    def __str__(self):
        return f"{self.title} - {self.quiz.course.code}"

    def is_overdue(self):
        return now() > self.due_date


class AssignmentSubmission(models.Model):
    """Student submissions for assignments"""
    assignment = models.ForeignKey(
        Assignment,
        on_delete=models.CASCADE,
        verbose_name=_("Assignment"),
        related_name="submissions"
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name=_("Student"),
        related_name="assignment_submissions"
    )
    submitted_file = models.FileField(
        upload_to='assignment_submissions/%Y/%m/%d/',
        verbose_name=_("Submitted File"),
        help_text=_("Upload your assignment file")
    )
    submission_text = models.TextField(
        blank=True,
        verbose_name=_("Submission Text"),
        help_text=_("Optional: Add notes or explanation")
    )
    submission_date = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Submission Date")
    )
    grade = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_("Grade"),
        help_text=_("Score awarded by teacher")
    )
    feedback = models.TextField(
        blank=True,
        verbose_name=_("Teacher Feedback"),
        help_text=_("Comments from the teacher")
    )
    graded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="graded_assignments",
        verbose_name=_("Graded By")
    )
    graded_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Graded At")
    )

    class Meta:
        verbose_name = _("Assignment Submission")
        verbose_name_plural = _("Assignment Submissions")
        unique_together = ['assignment', 'student']
        ordering = ['-submission_date']

    def __str__(self):
        return f"{self.student.get_full_name} - {self.assignment.title}"

    def is_late(self):
        return self.submission_date > self.assignment.due_date

    def is_graded(self):
        return self.grade is not None
