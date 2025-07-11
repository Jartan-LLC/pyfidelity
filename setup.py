"""
Setup script for Fidelity API v2.

This is the new setup file for the completely refactored Fidelity API.
"""

from setuptools import setup, find_packages
from pathlib import Path

# Read README for long description
readme_path = Path(__file__).parent / "README_v2.md"
if readme_path.exists():
    with open(readme_path, "r", encoding="utf-8") as f:
        long_description = f.read()
else:
    long_description = "Modern async/sync library for Fidelity trading automation"

setup(
    name="pyfidelity",
    version="2.0.0",
    author="Jartan",
    author_email="jartanftw@gmail.com",
    description="Modern async/sync library for Fidelity trading automation",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/JartanFTW/pyfidelity",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Intended Audience :: Financial and Insurance Industry",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Office/Business :: Financial :: Investment",
        "Topic :: Software Development :: Libraries :: Python Modules",
    ],
    python_requires=">=3.8",
    install_requires=[
        "playwright>=1.40.0",
        "playwright-stealth>=1.0.6",
        "pyotp>=2.8.0",
    ],
    extras_require={
        "dev": [
            "pytest>=7.0.0",
            "pytest-asyncio>=0.21.0",
            "pytest-mock>=3.10.0",
            "black>=23.0.0",
            "isort>=5.12.0",
            "mypy>=1.0.0",
            "flake8>=6.0.0",
        ],
        "test": [
            "pytest>=7.0.0",
            "pytest-asyncio>=0.21.0",
            "pytest-mock>=3.10.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "fidelity-api-example=examples.basic_usage:main",
        ],
    },
    keywords=[
        "fidelity",
        "trading",
        "api",
        "automation",
        "finance",
        "stocks",
        "async",
        "sync",
        "playwright",
    ],
    project_urls={
        "Bug Reports": "https://github.com/JartanFTW/pyfidelity/issues",
        "Source": "https://github.com/JartanFTW/pyfidelity",
        "Documentation": "https://github.com/JartanFTW/pyfidelity/wiki",
    },
)
