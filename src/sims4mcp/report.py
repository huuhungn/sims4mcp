"""Plain-text rendering shared by the CLI and the MCP server."""

from __future__ import annotations

from sims4mcp.models import Sim


def sim_lines(sim: Sim, household: str | None = None) -> list[str]:
    lines = [f"[{sim.id}] {sim.full_name}"]
    if sim.age:
        lines.append(f"  Age:      {sim.age.value}")
    if sim.gender:
        lines.append(f"  Gender:   {sim.gender.value}")
    if sim.mood:
        lines.append(f"  Mood:     {sim.mood}")
    if sim.traits:
        lines.append(f"  Traits:   {', '.join(sim.traits)}")
    if sim.likes:
        lines.append(f"  Likes:    {', '.join(sim.likes)}")
    if sim.dislikes:
        lines.append(f"  Dislikes: {', '.join(sim.dislikes)}")
    if sim.turn_ons:
        lines.append(f"  Turn-ons: {', '.join(sim.turn_ons)}")
    if sim.turn_offs:
        lines.append(f"  Turn-offs: {', '.join(sim.turn_offs)}")
    if sim.career:
        c = sim.career
        title = f", {c.title}" if c.title else ""
        lines.append(f"  Career:   {c.name} (level {c.level}{title})")
    if sim.skills:
        skills = ", ".join(
            f"{s.name} {s.level}" if s.level is not None else f"{s.name} ({s.points:.0f} pts)"
            for s in sorted(sim.skills, key=lambda s: -(s.level or 0))
        )
        lines.append(f"  Skills:   {skills}")
    if sim.moodlets:
        lines.append(f"  Moodlets: {', '.join(m.name for m in sim.moodlets)}")
    if sim.money:
        lines.append(f"  Money:    \u00a7{sim.money:,.0f}")
    if sim.is_death:
        lines.append(f"  Status:   Deceased ({sim.death_type or 'unknown cause'})")
    elif sim.death_type:
        lines.append(f"  Status:   Ghost ({sim.death_type})")
    if household:
        lines.append(f"  Household: {household}")
    if sim.relationships:
        lines.append("  Relationships (friendship / romance, -100..100):")
        for r in sorted(sim.relationships, key=lambda r: -abs(r.friendship) - abs(r.romance)):
            bits = f" [{', '.join(r.bits)}]" if r.bits else ""
            extra = [
                f"{label}: {value}"
                for label, value in (
                    ("attraction", r.attraction),
                    ("satisfaction", r.satisfaction),
                    ("sentiments", ", ".join(r.sentiments)),
                )
                if value
            ]
            more = f" · {' · '.join(extra)}" if extra else ""
            lines.append(f"    {r.sim_name}: {r.friendship:+.0f} / {r.romance:+.0f}{bits}{more}")
    return lines
