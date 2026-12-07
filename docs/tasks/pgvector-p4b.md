B1 CONFIRMED HOLE (found by Farhad's review of migration 0007): the third
branch of app_can_manage_chunk lets ANY active admin manage chunks of ANY
scope, and p_chunks_read ORs app_can_manage_chunk into SELECT. So an active
admin can SELECT, INSERT, UPDATE and DELETE private and foreign-group
chunks. Fix in a NEW migration 0008 (never edit 0007):
a) tests FIRST (they must be red against 0007): an ACTIVE admin context
cannot SELECT any private chunk, any chunk of a group the admin is not a
member of, or any chunk of an archived group; DELETE ... RETURNING
content and UPDATE ... RETURNING as admin on such chunks return nothing
and affect 0 rows; admin INSERT into a private or group document is
refused; an editor of an ARCHIVED group can neither read nor write; a
disabled user can neither read nor write on any branch; admin can still
manage ORG chunks; a private document deleted through the documents row
(admin delete-any) cascades its chunks away while the admin still cannot
SELECT them before or after.
b) rewrite app_can_manage_chunk: every branch requires an ACTIVE user;
private = the owner; group = an ACTIVE-group editor; org = an active
admin; NO admin branch for private or group scopes.
c) p_chunks_read must be app_can_read_chunk ONLY (drop the OR with
app_can_manage_chunk); manage is a subset of read after (b).
d) the existing test that pins "C3 admin delete-any" at chunk level must be
rewritten to the cascade mechanism; declare this contract change in the
commit message and the evidence (the earlier pin encoded the hole).
e) try wrapping current_setting in (SELECT ...) so it is evaluated once;
adopt it only if the B4 benchmark shows a gain and all tests stay green.
