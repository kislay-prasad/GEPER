# D-07: object-lock mode comparison, Governance versus Compliance (for Legal/Privacy input)

**Status: a comparison, NOT a decision.** The founder has asked that the mode **not** be finalised until Legal/Privacy has been heard. Nothing in
this repository defaults it: `CLINICAL_ARTIFACT_LOCK_MODE` has no default and an unset or invalid value leaves the artefact pipeline unconfigured,
so finalising and releasing refuse (fail closed). **No Legal or Privacy approval of either mode is claimed, and no statutory requirement is asserted
or encoded here.** Where a statement below is a property of the storage product it is attributed to the product's documentation; where it is
a consequence for GEPER it is mine and is labelled as such.

Sources used: the Amazon S3 Object Lock documentation (`object-lock.html`, `object-lock-managing.html`), read 2026-11-28. **Everything below about other
providers is unverified**; no other S3-compatible or on-premises provider is claimed to behave as described until `scripts/run_artifact_store_contract.py`
has passed against it and its own documentation has been read.

## 1. The two modes, as the product documents them (Amazon S3)

| | **Governance** | **Compliance** |
|---|---|---|
| Who can delete or overwrite the protected version before the date | A principal with the bypass permission (`s3:BypassGovernanceRetention`) who also sends the bypass header | **Nobody**, including the account's root user. The documented only exception is closing the whole account |
| Who can shorten or remove the retention period | The same bypass holder | **Nobody** |
| Can the period be **extended** | Yes | Yes |
| Legal hold | Independent of the retention period; no expiry; placed and removed by anyone granted `s3:PutObjectLegalHold`; blocks permanent deletion of the version | Same |
| Lifecycle expiry of a locked version | Cannot expire it; delete markers are not protected | Same |

## 2. The comparison the founder asked for

| Question | Governance | Compliance |
|---|---|---|
| **Early deletion and erasure** | Possible for a principal holding the bypass right. An erasure obligation that arises before the lock date **can be honoured** by the hospital's storage administrators, without closing the account | **Impossible** before the date by any means short of closing the account. An erasure obligation that arises before the lock date **cannot be honoured**; the object stays until the date passes |
| **Legal holds** | A hold blocks deletion of the version even for a bypass holder (the product documents that a permanent delete by version id is refused while a hold is on), so a hold is meaningful in both modes | Same |
| **Retention expiry** | At the date, the object is deletable (lifecycle or an explicit delete by a principal with delete rights). Nothing in GEPER deletes anything: that is a separate operator act | Same; but the date can only ever have been extended, never shortened, so a retention policy **set shorter later does not shorten what is already stored** (GEPER consequence) |
| **Administrator override capabilities** | A storage administrator with the bypass permission can shorten, remove or delete. This is the weaker guarantee against a privileged insider or a compromised administrative credential | No override exists; a compromised administrative credential cannot destroy or alter a locked version before the date |
| **Security implications** | The guarantee is only as strong as the control over the bypass permission and the account owner. Tamper-**evidence** (the hash in PostgreSQL, verification on read, reconciliation) is unchanged and does not depend on the mode | Strongest tamper-**resistance**; an accidental or mistaken lock also cannot be undone (a wrongly long retention date on a wrong object stays). The hash checks are the same |
| **Cloud and on-premises compatibility** | Amazon S3 documents it. **Other providers: unverified** | Amazon S3 documents it. **Other providers: unverified**; some on-premises products may not offer a true equivalent of the "not even the owner" property, and then a Compliance claim would not hold there. Must be tested per provider with the contract before the word is used |
| **GEPER cost of a wrong choice** | Choosing Governance and later needing Compliance: objects already written stay Governance (a mode cannot be tightened for existing versions by this interface; new writes can use the new mode) | Choosing Compliance and later needing an erasure route: objects already written cannot be erased early. **This is the irreversible direction** |

## 3. Questions only Legal/Privacy can answer (they decide the mode)

1. May a signed clinical report ever have to be erased **before** its retention date (a data-subject request, a court order, a mistaken record), and
   if so by whom and through what process? If yes, Compliance mode cannot serve that request.
2. Must the hospital be able to show that **not even its own administrators** could have altered a signed report? If yes, that points to Compliance.
3. What does the hospital's retention schedule require for signed reports, and may it ever be shorter than the product's default (adults 5 years, minors 10 years,
   which are the floor GEPER chose within the lab accreditation range named in the code and are explicitly **not** a legal finding)?
4. Which legal-hold authority will exist, who holds the new `Legal and Privacy` role, and what reference (matter number) must a hold carry?

## 4. What the software does in each mode (the same code serves both)

* The mode is a **recorded fact on each stored object** (`report_final_artifacts.lock_mode`), not a runtime switch on stored data.
* Retention is only ever **extended** through the interface (at first release: first release plus the report's own retention days); no code path shortens a lock.
* There is **no delete or overwrite** method anywhere in the application, in either mode; the credential given to the service must not carry delete or bypass rights.
* The legal-hold workflow (placement, request, different-person review, audit history, purge suspension, mirroring to the store's hold flag) works identically in both modes.

## 5. My recommendation (not a decision)

Do not choose by default. Obtain answers to questions 1 and 2 first: they decide it. If the answer to (1) is "yes, erasure before the date can be required", Governance with
tightly controlled bypass rights (and an audited bypass procedure) is the only mode that can serve it. If the answer to (1) is "no" and the answer to (2) is "yes",
Compliance is the stronger fit. Until then the system stays unconfigured and fails closed.
