# Third-party dependencies

The authored project files are distributed under the MIT license. This source
repository does not redistribute dependency binaries, container images or
vendor source. The build retrieves dependencies under their own licenses.

- pypdf 7.4.2: BSD-3-Clause; hash-locked wheel. Its installed license metadata
  and license file are checked in CI.
- System libseccomp: LGPL-2.1-or-later (reviewed Alpine package metadata).
- Python/Alpine and their system packages: individual upstream licenses. The
  CI inventories the built image. In the reviewed inventory the
  `.python-rundeps` virtual package lacked a license field; no assumption of
  an additional license is made.
- Test and review tooling (GitHub Actions, Playwright, pip-audit, Trivy) is
  fetched separately; no tool binaries are included.

Recheck licenses and applicable notices before distributing a built image
or bundled dependencies. Upstream package versions and advisories can change.
