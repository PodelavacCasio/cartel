"""Forms for self-service registration and profile editing."""
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Profile


class SignUpForm(UserCreationForm):
    """Public registration form. New users start as ``member``."""

    first_name = forms.CharField(max_length=150, required=False, label="Jméno")
    last_name = forms.CharField(max_length=150, required=False, label="Příjmení")
    email = forms.EmailField(required=True, label="E-mail")

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email", "password1", "password2")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        if commit:
            user.save()  # post_save signal creates the Profile (role=member)
        return user


class ProfileForm(forms.ModelForm):
    first_name = forms.CharField(max_length=150, required=False, label="Jméno")
    last_name = forms.CharField(max_length=150, required=False, label="Příjmení")
    email = forms.EmailField(required=False, label="E-mail")

    class Meta:
        model = Profile
        fields = ("job_title", "phone")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.user_id:
            self.fields["first_name"].initial = self.instance.user.first_name
            self.fields["last_name"].initial = self.instance.user.last_name
            self.fields["email"].initial = self.instance.user.email

    def save(self, commit=True):
        profile = super().save(commit=False)
        user = profile.user
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
            profile.save()
        return profile
