"""Every number the fraud engine uses, with the reason for it. Change them only here.

Points add up to a score for one account. No single sign is proof (CN-03, 2), so the largest
sign is worth less than FREEZE_SCORE: at least two must agree before we freeze.
"""

from datetime import timedelta

# Decisions
FREEZE_SCORE = 5  # two strong signs, or one strong sign and several weak ones
SURE_SCORE = 8  # from here on our confidence is HIGH
ASK_SCORE = 2  # below this the records speak for an ordinary payment; between the two we ask

# Finding the payments that a caller means
TONIGHT = timedelta(hours=24)  # older transfers are history, newer ones may belong to the theft
SAME_THEFT = timedelta(minutes=30)  # a crew empties an account in one go
AMOUNT_TOLERANCE = 0.02  # callers round: "85 thousand" for 85,400
TIME_TOLERANCE = timedelta(minutes=45)  # people in panic guess the time

# Following the money
MAX_HOPS = 6  # crews used two or three; more would only cost time
MAX_ACCOUNTS = 25  # keeps the lookups of one case to a few seconds
SMALL_SHARE = 0.05  # a payment below this share of the stolen money looks like daily spending
MIN_FOLLOWED = 500  # Taka. Smaller traces end in shops and harm more than they save
COMMISSION = 0.10  # a mule keeps a little, so 9,000 out can be the 9,500 that came in

# Signs for theft
POINTS_NEVER_DEALT = 2  # strangers do pay each other, but a victim rarely knows the thief
POINTS_ABOVE_HABIT = 3  # tonight's income does not fit the account's own past
ABOVE_HABIT = 1.5  # times the usual income of a whole month, in one night
POINTS_PASSED_ON = 3  # money that only passes through
PASSED_ON_SHARE = 0.7
PASSED_ON_WITHIN = timedelta(minutes=60)
POINTS_REPORTED_BY_OTHERS = 4  # another victim's money is in the same account
POINTS_STRANGERS = 2  # several first-time payers in one night
STRANGERS = 2
STRANGER_AMOUNT = 1_000  # Taka. Ignores the small change that friends send
POINTS_FROM_SUSPECT = 2  # the money comes from an account that we already judged
POINTS_WOKE_UP = 2  # unused for long, and busy tonight
ASLEEP = timedelta(days=60)
POINTS_CALLER_DENIES = 1  # only a claim, so it counts little
POINTS_UNUSUAL_FOR_PAYER = 1  # the victim never pays this much
UNUSUAL_FOR_PAYER = 1.5  # times the largest earlier payment
POINTS_NEW_ACCOUNT = 1  # honest people open accounts too
NEW_ACCOUNT = timedelta(days=90)
POINTS_SIM_CHANGED = 1  # "a recent SIM change alone is not a sign of fraud" (CN-02, 4)
SIM_CHANGED = timedelta(hours=72)
POINTS_SHARED_PHONE = 1  # families share phones (BC-C08)

# Signs against theft
POINTS_DEALT_BEFORE = -3  # the caller has paid this account on an earlier day
POINTS_DEALT_OFTEN = -5  # a regular partner
OFTEN = 3
POINTS_STEADY_BUSINESS = -4  # an honest shop is never frozen for a customer's money (CN-03, 3)
STEADY_MONTHS = 3
STEADY_AGE = timedelta(days=180)
POINTS_STORY_WRONG = -1  # the records contradict the caller, but honest people misremember too
POINTS_GOODS_DISPUTE = -4  # a quarrel over goods is not theft (rulebook, section 3)
