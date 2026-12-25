"""Keys of the PostgreSQL advisory locks that all processes share.

Each purpose has one key. Never give a key a second meaning: during an update, a
process of the old version can still hold it. The locks of single titles use hashed
keys (``miramedia/media_mutation_lock.py``).
"""

SCHEDULER_ADVISORY_LOCK_KEY = 4871260042
ADMIN_EMAILS_PROMOTION_LOCK_KEY = 4871260043
ENCODE_PREVIEW_LOCK_KEY = 4871260044
FIRST_USER_LOCK_KEY = 4871260045
IMPORT_QUEUE_LOCK_KEY = 4871260046
TASK_SCHEMA_LOCK_KEY = 4871260047
FULFILLMENT_LOCK_KEY = 4871260048
# Only one worker at a time can create requests in Seerr.
SEERR_PUSH_LOCK_KEY = 4871260049
# The first of a range: the ID of the request is added.
SEERR_ACTION_LOCK_KEY_BASE = 4871260100
