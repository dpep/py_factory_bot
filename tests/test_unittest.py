import os
import re
import sys
import unittest
from pathlib import Path

import pytest

from factory_bot import FactoryBotMixin, FactoryError

pytest_plugins = ["pytester"]

SUPPORT = str(Path(__file__).parent)  # holds support.django_app

# Every setup and test consumes fake before printing, so a test would shift without its own seed.
TESTS = """
import unittest

from factory_bot import FactoryBotMixin, FactoryError, create, f, factory, fake, persist_with


@factory(dict)
def thing():
    f.name = fake.first_name


class First(FactoryBotMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):  # no super(): still seeded from the class
        fake.name()
        cls.shared = fake.name()
        cls.saved = []
        persist_with(cls.saved.append)
        create(thing)
        print(f"First.class={cls.shared}")

    def setUp(self):  # no super() either
        fake.name()

    def test_a(self):
        fake.name(), fake.unique.random_int(1, 9)
        print(f"First.test_a={fake.name()} {fake.unique.random_int(1, 9)}")

    def test_b(self):
        print(f"First.test_b={fake.name()} {fake.unique.random_int(1, 9)}")

    def test_class_hook_lasts_and_a_test_hook_nests_inside_it(self):
        before = len(self.saved)
        mine = []
        persist_with(mine.append)
        create(thing)
        assert len(mine) == 1 and len(self.saved) == before


class Second(FactoryBotMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fake.name()
        print(f"Second.class={fake.name()}")

    def setUp(self):
        persist_with(lambda obj: None)
        if self._testMethodName == "test_setup_fails":
            raise RuntimeError("setUp failed after persist_with")

    def test_c(self):
        print(f"Second.test_c={fake.name()}")

    def test_setup_fails(self):
        pass


class Called(FactoryBotMixin, unittest.TestCase):
    def __call__(self, *args, **kwargs):  # no super(): still seeded, and its hook still ends
        return self.run(*args, **kwargs)

    def setUp(self):
        persist_with(lambda obj: None)

    def test_d(self):
        print(f"Called.test_d={fake.name()}")


class Plain(FactoryBotMixin, unittest.TestCase):
    def test_no_hook_outlives_its_test_or_class(self):
        with self.assertRaises(FactoryError):
            create(thing)
"""


def data(output):
    return dict(re.findall(r"([A-Z][a-z]\w*\.\w+)=(.+)$", output, re.MULTILINE))


def unittest_run(pytester, *names):
    names = names or ("test_data",)
    result = pytester.run(sys.executable, "-m", "unittest", *names)
    return result.stdout.str(), result.stderr.str()


@pytest.fixture
def suite(pytester):
    pytester.makepyfile(test_data=TESTS)
    return pytester


def test_unittest_gives_the_same_data_alone_in_the_suite_and_in_any_order(suite):
    together, report = unittest_run(suite)
    reverse, _ = unittest_run(
        suite,
        "test_data.Second",
        "test_data.First.test_b",
        "test_data.First.test_a",
        "test_data.Called",
        "test_data.Plain",
    )
    alone_b, _ = unittest_run(suite, "test_data.First.test_b")
    alone_second, _ = unittest_run(suite, "test_data.Second.test_c")

    assert "errors=1" in report  # test_setup_fails, and nothing else
    assert data(reverse) == data(together)
    assert data(alone_b).items() <= data(together).items()
    assert data(alone_second).items() <= data(together).items()
    assert len(set(data(together).values())) == len(data(together)) == 6


def test_a_test_hook_ends_with_the_test_and_a_class_hook_with_the_class(suite):
    order = ["test_data.First", "test_data.Second", "test_data.Plain"]
    _, report = unittest_run(suite, *order)
    _, reverse = unittest_run(suite, *reversed(order))

    assert report.rstrip().endswith("FAILED (errors=1)")  # test_setup_fails
    assert reverse.rstrip().endswith("FAILED (errors=1)")


def test_pytest_gives_the_same_data_as_unittest(suite):
    under_unittest, _ = unittest_run(suite)
    result = suite.runpytest("-s", "-p", "no:randomly")
    # pytest counts setUp's raise as a failure.
    result.assert_outcomes(passed=6, failed=1)

    assert data(result.stdout.str()) == data(under_unittest)


OTHER_MIXINS = """
import unittest

from factory_bot import FactoryBotMixin, FactoryError, create, f, factory, fake, persist_with


@factory(dict)
def thing():
    f.name = fake.first_name


class ClassData:
    @classmethod
    def setUpClass(cls):  # before super(), and listed before FactoryBotMixin
        persist_with(lambda obj: None)
        print(f"Mixed.class={fake.name()}")
        super().setUpClass()


class CallData:
    def __call__(self, *args, **kwargs):
        persist_with(lambda obj: None)
        print(f"Mixed.call={fake.name()}")
        return super().__call__(*args, **kwargs)


class Early(FactoryBotMixin, unittest.TestCase):
    def test_a(self):
        fake.name()


class Mixed(ClassData, CallData, FactoryBotMixin, unittest.TestCase):
    def test_x(self):
        pass


class Plain(FactoryBotMixin, unittest.TestCase):
    def test_no_hook_outlives_its_test_or_class(self):
        with self.assertRaises(FactoryError):
            create(thing)
"""


def test_a_mixin_listed_before_it_is_seeded_and_its_hooks_end(pytester):
    pytester.makepyfile(test_mixins=OTHER_MIXINS)
    together, report = unittest_run(pytester, "test_mixins")
    alone, _ = unittest_run(pytester, "test_mixins.Mixed")

    assert report.rstrip().endswith("OK"), report
    assert data(alone) == data(together)
    assert len(data(together)) == 2


DJANGO_SETTINGS = """
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
INSTALLED_APPS = ["django.contrib.contenttypes", "support.django_app"]
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
"""

DJANGO_TESTS = """
from django.test import TestCase

from factory_bot import FactoryBotMixin, FactoryError, create, f, factory, fake, persist_with
from support.django_app.models import Author

saved = []  # not on the class: Django copies setUpTestData's attributes for each test


@factory(Author)
def author():
    f.name = fake.name


class WithData(FactoryBotMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        fake.name()
        persist_with(lambda obj: (obj.save(), saved.append(obj)))
        cls.author = create(author)
        print(f"WithData.class={cls.author.name}")

    def test_a(self):
        fake.name()
        print(f"WithData.test_a={create(author).name}")

    def test_b(self):
        before = len(saved)
        create(author)
        assert len(saved) == before + 1  # the class's hook, still set


class Later(FactoryBotMixin, TestCase):
    def test_c(self):
        before = len(saved)
        print(f"Later.test_c={create(author).name}")
        assert len(saved) == before  # WithData's hook ended with it
"""


def django_run(pytester, *args):
    result = pytester.run(
        sys.executable,
        "-m",
        "django",
        "test",
        "--settings=dj_settings",
        "--noinput",
        *args,
    )
    assert "OK" in result.stderr.str(), result.stderr.str()
    return data(result.stdout.str())


@pytest.fixture
def django_suite(pytester, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([SUPPORT, str(pytester.path)]))
    pytester.makepyfile(dj_settings=DJANGO_SETTINGS, test_dj=DJANGO_TESTS)
    return pytester


def test_django_set_up_test_data_is_the_same_alone_and_in_any_order(django_suite):
    together = django_run(django_suite, "test_dj")
    reverse = django_run(django_suite, "test_dj", "--reverse")
    alone = django_run(django_suite, "test_dj.WithData.test_a")

    assert reverse == together
    assert alone.items() <= together.items()
    assert len(set(together.values())) == len(together) == 3


def test_listing_the_mixin_after_test_case_is_an_error():
    with pytest.raises(FactoryError) as error:

        class Backwards(unittest.TestCase, FactoryBotMixin):
            pass

    assert "class Backwards(FactoryBotMixin, TestCase):" in str(error.value)


def test_a_mixin_of_its_own_can_come_before_test_case():
    class Base(FactoryBotMixin):
        pass

    class Tests(Base, unittest.TestCase):
        pass

    with pytest.raises(FactoryError, match=r"class Late\(Base, TestCase\):"):

        class Late(unittest.TestCase, Base):
            pass

    assert Tests
