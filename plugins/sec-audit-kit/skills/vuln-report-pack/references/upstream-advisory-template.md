# Upstream GitHub Security Advisory Template (Private Disclosure / CVE Request)

Use this template when privately reporting a verified vulnerability to an open-source repository via **Security → Advisories → Report a vulnerability** (GitHub CNA).

```markdown
## Summary
`<Product>` versions `<vX.Y.Z>` through `<vA.B.C>` (verified on commit `<short-sha>`) contain a `<vulnerability class, e.g., Path Traversal / Arbitrary File Overwrite>` in `<component/module>`.

## Affected Versions
- Confirmed affected: `<vX.Y.Z>` – `<vA.B.C>`
- Introducing commit: `<commit-sha>`
- Latest checked `main` commit: `<head-sha>`

## Root Cause (Code-Level Analysis)
1. **Entry point**: `<relative/path.py>:<line>` accepts `<untrusted input parameter>` without `<missing validation>`.
2. **Propagation**: `<relative/path.py>:<line>` forwards the value unchanged to `<downstream component>`.
3. **Sink**: `<relative/path.py>:<line>` passes the unvalidated value directly to `<dangerous sink>`.

## Preconditions & Exposure
- Authentication required: `<None / API key / specific role>`
- Configuration required: `<Default configuration / specific flag>`
- Network exposure: `<HTTP API / RPC port / Proxy admin route>`

## Impact
An attacker able to reach `<service/interface>` can `<concise verified impact>` under the privileges of the service process.

## Suggested Minimal Fix
- Canonicalize and enforce an allowlisted base directory (`os.path.realpath` + `os.path.commonpath`), OR
- Restrict deserialization / enforce authentication middleware on `<admin/control routes>`, OR
- Validate URL schemes and block loopback/link-local/private IP ranges after DNS resolution.

```diff
--- a/<relative/path.py>
+++ b/<relative/path.py>
@@ -<line>,<count> +<line>,<count> @@
-    <vulnerable line>
+    <validated safe replacement>
```

## Disclosure & Credit
- Coordinated disclosure window: standard 90-day timeline (flexible upon maintainer request).
- Please let us know if you would like to request a CVE via GitHub Security Advisories once confirmed.
```
