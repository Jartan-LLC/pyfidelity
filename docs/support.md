# Support policy

What pyfidelity promises about versions, Pythons, fixes and deprecations. From 4.0.0 on,
[semantic versioning](https://semver.org/) covers the names exported by `pyfidelity`,
`pyfidelity.models` and `pyfidelity.exceptions`: a minor or patch release doesn't break them. Two
things about them aren't covered and can change in any release:

- The constructors of the exceptions and of every model but `Order`. Your code builds
  `FidelityAsyncClient` and `Order`; pyfidelity builds the rest.
- An exception's message, and the keys and values of its `context`. Match on the exception's class
  and its typed attributes, which the [Exception Handling Guide](exceptions.md) lists.

## Python versions

pyfidelity supports Python 3.13 and 3.14.

A Python version stays supported until its CPython end of life. After that date, a minor or major
release may drop it; a patch release never does. The changelog announces the drop, and the release
raises `requires-python`, so an installer on the dropped version keeps choosing the last release that
supported it.

## Which versions get fixes

Only the latest major version gets fixes, bug and security fixes alike, each in a new release of its
latest minor version. No fix is backported to an earlier minor or major version.

## Deprecations

From 4.0.0 on, a deprecated public name emits `DeprecationWarning` for at least one minor release, and
is removed only in a major release.

4.0.0 itself removes names without that warning. The
[changelog](https://github.com/Jartan-LLC/pyfidelity/blob/main/CHANGELOG.md) lists them.
