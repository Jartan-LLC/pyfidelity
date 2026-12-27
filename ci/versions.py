"""Tell a release from a pre-release, for the release workflows.

A tag's version may be written under PEP 440 or SemVer. A version both schemes
accept is read as PEP 440, as PyPI reads it.

`release_notes.py --prerelease` imports `is_prerelease` for `release.yml`, and
`release_notes.py --full-release` imports `is_full_release` for `pages.yml`. Standard
library only, so the workflows need nothing but the runner's ``python3``.
"""

import re

# PEP 440's own pattern (its Appendix B), without the leading `v` the tag loses.
_PEP_440 = re.compile(
    r"""
    (?:(?P<epoch>[0-9]+)!)?
    (?P<release>[0-9]+(?:\.[0-9]+)*)
    (?P<pre>[-_.]?(?P<pre_l>a|b|c|rc|alpha|beta|pre|preview)[-_.]?(?P<pre_n>[0-9]+)?)?
    (?P<post>(?:-(?P<post_n1>[0-9]+))|(?:[-_.]?(?P<post_l>post|rev|r)[-_.]?(?P<post_n2>[0-9]+)?))?
    (?P<dev>[-_.]?(?P<dev_l>dev)[-_.]?(?P<dev_n>[0-9]+)?)?
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
    """,
    re.VERBOSE | re.IGNORECASE,
)
# The pattern semver.org gives for SemVer 2.0.0.
_SEMVER = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(?P<prerelease>(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?"
)


def is_prerelease(version: str) -> bool:
    """Return whether ``version`` is a pre-release under PEP 440 or SemVer.

    A version both schemes accept is read as PEP 440, as PyPI reads it, so
    ``1.2.0-1`` is a post-release there and not a pre-release.

    Args:
        version: The version without the tag's leading ``v``.

    Returns:
        True for a PEP 440 pre-release or development release (``1.2.0rc1``,
        ``1.2.0.dev3``) or a SemVer pre-release (``1.2.0-alpha.1``); False for
        a release and for a string that is no version.
    """
    if pep_440 := _PEP_440.fullmatch(version):
        return bool(pep_440["pre"] or pep_440["dev"])
    semver = _SEMVER.fullmatch(version)
    return semver is not None and semver["prerelease"] is not None


def is_full_release(version: str) -> bool:
    """Return whether ``version`` is a version under PEP 440 or SemVer and no pre-release.

    Args:
        version: The version without the tag's leading ``v``.

    Returns:
        True for a release or post-release (``1.2.0``, ``1.2.0.post1``); False for a
        pre-release and for a string that is no version (``5-wip``).
    """
    is_version = _PEP_440.fullmatch(version) or _SEMVER.fullmatch(version)
    return is_version is not None and not is_prerelease(version)
