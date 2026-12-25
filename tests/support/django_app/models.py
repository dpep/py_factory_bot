from django.db import models


class Author(models.Model):
    name = models.CharField(max_length=100)


class Book(models.Model):
    title = models.CharField(max_length=100)
    author = models.ForeignKey(Author, on_delete=models.CASCADE)


class Note(models.Model):
    body = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)


class Tag(models.Model):
    name = models.CharField(max_length=100)


class Article(models.Model):
    title = models.CharField(max_length=100)
    tags = models.ManyToManyField(Tag)


class StrictNote(Note):
    """A save() override that takes no keywords."""

    class Meta:
        proxy = True

    def save(self):
        super().save()


class Label(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(
        max_length=100, unique=True, null=True, db_column="label_code"
    )
    abbr = models.CharField(max_length=2, unique=True, null=True)


class Pairing(models.Model):
    left = models.CharField(max_length=100)
    right = models.CharField(max_length=100)

    class Meta:
        unique_together = (("left", "right"),)


class Profile(models.Model):
    author = models.OneToOneField(Author, on_delete=models.CASCADE)
