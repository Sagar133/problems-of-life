# Why alcohol leaves the body at a roughly fixed rate, not a fixed fraction.
#
# Alcohol dehydrogenase works by Michaelis and Menten. Its half-saturation constant for ethanol is
# about 1 mM (a typical textbook value; people differ). Blood alcohol of 0.08 g/dL is about 17 mM,
# and 0.04 g/dL about 9 mM. The enzyme amount and turnover below only scale the rate: the claims
# are about fractions of the top speed, which they do not change.

# Dividing the Michaelis–Menten rate by its top speed cancels enzyme amount
# and turnover. Checking catalysts with Totum 0.10 also runs its dependencies,
# including a costly simulation theorem, so check this reduced fraction directly.
half_saturation = exact("0.001")  # mol/L, about 1 mM


def share_of_top_speed(alcohol):
    return alcohol / (half_saturation + alcohol)


@theorem
def near_the_legal_limit_the_enzyme_is_nearly_flat_out():
    """At 17 mM (about 0.08 g/dL) the enzyme runs above 94% of its top speed."""
    return share_of_top_speed(exact("0.017")) > exact("0.94")


@theorem
def at_half_that_it_is_still_close():
    """At 9 mM (about 0.04 g/dL), half as much alcohol, it still runs above 89% of its top speed."""
    return share_of_top_speed(exact("0.009")) > exact("0.89")


@theorem
def halving_the_alcohol_barely_slows_it():
    """Halving the alcohol from 17 mM to 8.5 mM slows the enzyme by less than 6 points of its top
    speed. Exponential (first-order) clearance would halve the rate."""
    return share_of_top_speed(exact("0.017")) - share_of_top_speed(exact("0.0085")) < exact("0.06")
