def apply(vet):
    vet.module("soc_top").insert_text("  // u_periph: reviewed, see TB-12", after="u_periph")
