from pathlib import Path

from setuptools import find_packages, setup

# Read README for long description
readme_path = Path(__file__).parent / "README.md"
if readme_path.exists():
    with open(readme_path, "r", encoding="utf-8") as f:
        long_description = f.read()
else:
    long_description = "Modern async library for Fidelity trading automation"


# Read requirements from files
def read_requirements(filename):
    """Read requirements from a file, ignoring comments and empty lines.

    A missing file raises instead of returning no requirements: the wheel is
    built from the sdist, and an empty list there publishes a package that
    declares no dependencies. MANIFEST.in puts the files in the sdist.
    """
    req_path = Path(__file__).parent / filename
    with open(req_path, "r", encoding="utf-8") as f:
        return [
            line.strip()
            for line in f
            if line.strip() and not line.strip().startswith("#")
        ]


# Get install and dev requirements
install_requires = read_requirements("requirements.txt")
dev_requires = read_requirements("requirements-dev.txt")

setup(
    name="pyfidelity",
    version="2.1.20",
    author="Jartan",
    author_email="jartanftw@gmail.com",
    description="Modern async library for Fidelity trading automation",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/the-Jamz/pyfidelity",
    packages=find_packages(include=["pyfidelity", "pyfidelity.*"]),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Intended Audience :: Financial and Insurance Industry",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Office/Business :: Financial :: Investment",
        "Topic :: Software Development :: Libraries :: Python Modules",
    ],
    python_requires=">=3.10",
    install_requires=install_requires,
    extras_require={
        "dev": dev_requires,
    },
    entry_points={},
    keywords=[
        "fidelity",
        "trading",
        "api",
        "automation",
        "finance",
        "stocks",
        "async",
        "playwright",
    ],
    project_urls={
        "Bug Reports": "https://github.com/the-Jamz/pyfidelity/issues",
        "Source": "https://github.com/the-Jamz/pyfidelity",
        "Documentation": "https://github.com/the-Jamz/pyfidelity/wiki",
    },
)
