"""How long the desk waits, in city minutes, with the reason for each number. Change them only here."""

from datetime import timedelta

LOOK_AGAIN = timedelta(minutes=2)  # money can move at any time, and lookups are free
SHARE_LOOKUPS = timedelta(minutes=1)  # cases of one run use the same answers for so long, and events refresh them
SHARE_SECONDS = 6.0  # at least, in real seconds: the city's limit does not grow when the city goes faster
RENEW_AFTER = 1 / 3  # of its length. A bank can end a freeze earlier than its document says (we saw 20 minutes
# instead of 30), a request takes 6 minutes, and a silent bank costs a few more
SHORTEST_LIFE = timedelta(minutes=12)  # one odd early end must not make us renew all the time
CLOSE_BEFORE_END = timedelta(minutes=4)  # time to write and send the closing, with one repeat
CLOSE_SECONDS = 20  # the same in real seconds: our own work does not get faster when the city does
WAIT_FOR_CALLER = timedelta(minutes=20)  # then an unclear report is decided with what we have
ASK_AGAIN = timedelta(minutes=10)  # for a police report that the caller did not have yet
MAX_ASKS = 3  # for the same thing
MAX_REJECTIONS = 6  # for one account in one case: enough to correct every kind of mistake once
MIN_FREEZE = 500  # Taka. Freezing less harms more than it saves
