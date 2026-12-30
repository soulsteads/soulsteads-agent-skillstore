-- Close old review requests in the group edit transaction. The immutable
-- ticket stays in promotion history and remains valid as a paging cursor.
-- A null reviewer distinguishes withdrawal from an independent human decision.
UPDATE selected_submissions SET status='rejected', reviewer=NULL, decided_at=?,
    note='Withdrawn automatically because the sync group was changed or deleted.'
WHERE status='pending' AND id IN (SELECT ticket FROM sync_shares WHERE generation=?)
