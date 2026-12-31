"""Resolve a stage once. Cost learning remains a shared post-processing step."""


def resolve(mode, starhole):
    return starhole() if mode == "starhole" else mode


def command(p, mode, action, plain, harvest, weave):
    if mode == "custom":
        return p.custom_cast_command()
    if mode == "rotate":
        return harvest
    if mode == "weave" and (action or p.cast_action()) != "plain":
        return weave
    return plain


def cost(p, mode, action):
    # Only ordinary casts and stamina-based custom commands learn from rejections.
    if mode == "rotate":
        return 0, False
    if mode == "custom":
        return (p.custom_cast_cost(), True) if p.custom_trigger_stamina() else (0, False)
    if mode == "weave" and (action or p.cast_action()) != "plain":
        return p.weave_cost(), False
    return p.stamina_cost, True
