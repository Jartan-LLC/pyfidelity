from setuptools import setup

with open("README.md", "r") as f:
    long_description = f.read()

setup(
    name="pyfidelity",
    version="0.0.17",
    author="Greenseed Industries",
    description="An unofficial API for Fidelity",
    long_description=long_description,
    long_description_content_type="text/markdown",
    license="GPL",
    url="https://github.com/the-Jamz/pyfidelity",
    keywords=["FIDELITY", "API"],
    install_requires=["playwright", "playwright-stealth", "pyotp"],
    packages=["pyfidelity"],
)
