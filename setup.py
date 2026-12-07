import os
from setuptools import find_packages, setup

with open(os.path.join(os.path.dirname(__file__), "README.md"), encoding="utf-8") as readme:
    README = readme.read()

setup(
    name="openimis-be-grant_management",
    version="1.0.0",
    packages=find_packages(),
    include_package_data=True,
    license="GNU AGPL v3",
    description="Beneficiary grant and business-plan management for openIMIS.",
    long_description=README,
    long_description_content_type="text/markdown",
    url="https://openimis.org/",
    author="OpenIMIS",
    author_email="info@openimis.org",
    install_requires=[
        "django",
        "openimis-be-core",
        "openimis-be-individual",
        "openimis-be-payroll",
        "openimis-be-social_protection",
        "openimis-be-tasks_management",
        "openimis-be-workflow",
    ],
    classifiers=[
        "Environment :: Web Environment",
        "Framework :: Django",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: GNU Affero General Public License v3",
        "Operating System :: OS Independent",
        "Programming Language :: Python",
        "Programming Language :: Python :: 3",
    ],
)