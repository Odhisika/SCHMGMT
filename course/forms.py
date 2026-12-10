from django import forms
from accounts.models import User
from core.models import Term
from .models import Program, Course, CourseAllocation, Upload, UploadVideo, LessonNote
from accounts.models import SubClass


class ProgramForm(forms.ModelForm):
    class Meta:
        model = Program
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        self.school = kwargs.pop("school", None)
        super().__init__(*args, **kwargs)
        self.fields["title"].widget.attrs.update({"class": "form-control"})
        self.fields["summary"].widget.attrs.update({"class": "form-control"})

        if self.school:
            from school.division_utils import get_division_choices

            self.fields["division"].choices = get_division_choices(self.school)


class CourseAddForm(forms.ModelForm):
    replicate_to = forms.MultipleChoiceField(
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Also add to these classes"
    )

    class Meta:
        model = Course
        fields = ["title", "code", "summary", "level", "is_core_subject", "is_elective"]
        # Exclude program, school, term as they will be handled automatically

    def __init__(self, *args, **kwargs):
        self.school = kwargs.pop("school", None)
        super().__init__(*args, **kwargs)
        from school.division_utils import get_level_choices

        levels = get_level_choices(self.school)
        self.fields['replicate_to'].choices = levels
        self.fields['level'].choices = [("", "---------")] + list(levels)

        self.fields["title"].widget.attrs.update({"class": "form-control"})
        self.fields["code"].widget.attrs.update({"class": "form-control"})
        self.fields["summary"].widget.attrs.update({"class": "form-control", "rows": 3})
        self.fields["level"].widget.attrs.update({"class": "form-control"})
        # self.fields["term"].widget.attrs.update({"class": "form-control"}) # Handled automatically


class CourseAllocationForm(forms.ModelForm):
    courses = forms.ModelMultipleChoiceField(
        queryset=Course.objects.none(),
        widget=forms.CheckboxSelectMultiple(
            attrs={"class": "browser-default checkbox"}
        ),
        required=True,
    )
    teacher = forms.ModelChoiceField(
        queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": "browser-default custom-select"}),
        label="Teacher",
    )
    sub_class = forms.ModelChoiceField(
        queryset=SubClass.objects.none(), required=False,
        widget=forms.Select(attrs={"class": "browser-default custom-select"}),
        label="Class stream",
    )

    class Meta:
        model = CourseAllocation
        fields = ["teacher", "sub_class", "courses"]

    def __init__(self, *args, **kwargs):
        request = kwargs.pop("request", None)
        division_filter = kwargs.pop("division_filter", None)
        super(CourseAllocationForm, self).__init__(*args, **kwargs)
        
        if request:
            teachers = User.objects.filter(is_lecturer=True, school=request.school)
            courses = Course.objects.filter(school=request.school).order_by("program", "level", "title")
            streams = SubClass.objects.filter(school=request.school, is_active=True).order_by("level", "display_order", "name")
            self.fields["sub_class"].queryset = streams
            selected_stream = None
            stream_id = self.data.get("sub_class") or self.initial.get("sub_class")
            if stream_id:
                selected_stream = streams.filter(pk=stream_id).first()
            if selected_stream:
                courses = courses.filter(level=selected_stream.level)
                # A course may be taught by different teachers in different streams.
                occupied_ids = CourseAllocation.objects.filter(
                    teacher__school=request.school,
                    sub_class=selected_stream,
                ).values_list("courses__id", flat=True)
                courses = courses.exclude(id__in=occupied_ids)
            else:
                # Streamless allocation is the whole-level assignment (used by
                # JHS and schools without configured streams).
                occupied_ids = CourseAllocation.objects.filter(
                    teacher__school=request.school, sub_class__isnull=True
                ).values_list("courses__id", flat=True)
                courses = courses.exclude(id__in=occupied_ids)
            
            # Apply Division Filter if present
            if division_filter:
                from accounts.utils import get_levels_for_division
                # Filter teachers by division
                teachers = teachers.filter(division=division_filter)
                
                # Filter courses by levels in that division
                division_levels = get_levels_for_division(division_filter, school=request.school)
                courses = courses.filter(level__in=division_levels)

            self.fields["teacher"].queryset = teachers
            self.fields["courses"].queryset = courses

            # Update teacher labels to show department and division
            teacher_choices = []
            for t in teachers:
                info = []
                if t.department: info.append(t.department.title)
                if t.division: info.append(t.division)
                info_str = f" [{', '.join(info)}]" if info else ""
                
                teacher_choices.append((t.id, f"{t.get_full_name}{info_str}"))
            self.fields["teacher"].choices = [("", "---------")] + teacher_choices
        else:
            self.fields["teacher"].queryset = User.objects.filter(is_lecturer=True)
            self.fields["courses"].queryset = Course.objects.all().order_by("level")

    def clean(self):
        cleaned = super().clean()
        stream = cleaned.get("sub_class")
        courses = cleaned.get("courses")
        if stream and courses and courses.exclude(level=stream.level).exists():
            self.add_error("courses", "Selected subjects must belong to the selected class level.")
        return cleaned


class EditCourseAllocationForm(forms.ModelForm):
    courses = forms.ModelMultipleChoiceField(
        queryset=Course.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        required=True,
    )
    teacher = forms.ModelChoiceField(
        queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": "browser-default custom-select"}),
        label="Teacher",
    )
    sub_class = forms.ModelChoiceField(
        queryset=SubClass.objects.none(), required=False,
        widget=forms.Select(attrs={"class": "browser-default custom-select"}),
        label="Class stream",
    )

    class Meta:
        model = CourseAllocation
        fields = ["teacher", "sub_class", "courses"]

    def __init__(self, *args, **kwargs):
        request = kwargs.pop("request", None)
        super(EditCourseAllocationForm, self).__init__(*args, **kwargs)
        if request:
            teachers = User.objects.filter(is_lecturer=True, school=request.school)
            self.fields["teacher"].queryset = teachers
            self.fields["sub_class"].queryset = SubClass.objects.filter(
                school=request.school, is_active=True
            ).order_by("level", "display_order", "name")
            courses_qs = Course.objects.filter(school=request.school).order_by(
                "program", "level"
            )

            stream = self.instance.sub_class if self.instance else None
            selected_stream_id = self.data.get("sub_class") or request.GET.get("sub_class")
            if selected_stream_id:
                stream = self.fields["sub_class"].queryset.filter(pk=selected_stream_id).first()
                if stream and not self.is_bound:
                    self.initial["sub_class"] = stream.pk
            if stream:
                courses_qs = courses_qs.filter(level=stream.level)
                occupied_ids = CourseAllocation.objects.filter(
                    teacher__school=request.school, sub_class=stream
                ).exclude(pk=self.instance.pk).values_list("courses__id", flat=True)
                courses_qs = courses_qs.exclude(id__in=occupied_ids)
            else:
                occupied_ids = CourseAllocation.objects.filter(
                    teacher__school=request.school, sub_class__isnull=True
                ).exclude(pk=self.instance.pk).values_list("courses__id", flat=True)
                courses_qs = courses_qs.exclude(id__in=occupied_ids)
                if self.instance and self.instance.teacher.department:
                    courses_qs = courses_qs.filter(program=self.instance.teacher.department)

            self.fields["courses"].queryset = courses_qs

            # Update teacher labels to show department
            teacher_choices = []
            for t in teachers:
                dept_label = f" [{t.department.title}]" if t.department else ""
                teacher_choices.append((t.id, f"{t.get_full_name}{dept_label}"))
            self.fields["teacher"].choices = [("", "---------")] + teacher_choices
        else:
            self.fields["teacher"].queryset = User.objects.filter(is_lecturer=True)
            self.fields["courses"].queryset = Course.objects.all().order_by("level")

    def clean(self):
        cleaned = super().clean()
        stream = cleaned.get("sub_class")
        courses = cleaned.get("courses")
        if stream and courses and courses.exclude(level=stream.level).exists():
            self.add_error("courses", "Selected subjects must belong to the selected class level.")
        return cleaned


# Upload files to specific course
class UploadFormFile(forms.ModelForm):
    class Meta:
        model = Upload
        fields = (
            "title",
            "file",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["title"].widget.attrs.update({"class": "form-control"})
        self.fields["file"].widget.attrs.update({"class": "form-control"})


# Upload video to specific course
class UploadFormVideo(forms.ModelForm):
    class Meta:
        model = UploadVideo
        fields = (
            "title",
            "video",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["title"].widget.attrs.update({"class": "form-control"})
        self.fields["video"].widget.attrs.update({"class": "form-control"})


# Lesson Note Form
class LessonNoteForm(forms.ModelForm):
    class Meta:
        model = LessonNote
        fields = [
            'course', 'term', 'week_number', 'title', 'topic',
            'objectives', 'content', 'methodology', 'assessment',
            'resources_needed', 'homework', 'attachment'
        ]
        widgets = {
            'objectives': forms.Textarea(attrs={'rows': 3}),
            'content': forms.Textarea(attrs={'rows': 4}),
            'methodology': forms.Textarea(attrs={'rows': 3}),
            'assessment': forms.Textarea(attrs={'rows': 2}),
            'resources_needed': forms.Textarea(attrs={'rows': 2}),
            'homework': forms.Textarea(attrs={'rows': 2}),
        }
    
    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        
        # Apply form-control class to all fields
        for field_name, field in self.fields.items():
            if field_name == 'attachment':
                field.widget.attrs.update({'class': 'form-control-file'})
            else:
                field.widget.attrs.update({'class': 'form-control'})
        
        # Filter courses based on user's allocated courses and division
        if user:
            # Get courses allocated to this teacher
            allocated_course_ids = CourseAllocation.objects.filter(
                teacher=user
            ).values_list('courses__id', flat=True)
            
            # Filter by division if not admin
            if not (user.is_superuser or user.is_school_admin):
                self.fields['course'].queryset = Course.objects.filter(
                    id__in=allocated_course_ids,
                    level__in=user.get_division_levels()
                ).order_by('level', 'title')
            else:
                self.fields['course'].queryset = Course.objects.filter(
                    id__in=allocated_course_ids
                ).order_by('level', 'title')
        
        # Filter to current and future terms
        self.fields['term'].queryset = Term.objects.all().order_by('-is_current_term', '-term')


class LessonNoteAdminReviewForm(forms.ModelForm):
    """Form for admin to review and approve/reject lesson notes"""
    class Meta:
        model = LessonNote
        fields = ['status', 'admin_comments']
        widgets = {
            'admin_comments': forms.Textarea(attrs={'rows': 3}),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only allow APPROVED or REJECTED status
        self.fields['status'].choices = [
            ('APPROVED', 'Approved'),
            ('REJECTED', 'Needs Revision'),
        ]
        self.fields['status'].widget.attrs.update({'class': 'form-control'})
        self.fields['admin_comments'].widget.attrs.update({'class': 'form-control'})
        self.fields['admin_comments'].required = True
