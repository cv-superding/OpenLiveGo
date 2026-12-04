using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Chooses which map node to enter: the route is arithmetic on HP, gold and node types.
/// </summary>
/// <remarks>
/// This planner did not exist, and the 2026-12-03 run is what its absence costs. The agent walked into
/// the Bygone Effigy -- 127 HP, +10 Strength, 23 damage a turn -- at 16/80, lost 0/80 to 8/127, and the
/// screenshot that reported it shows three potions still in the belt. Nothing in this build ever
/// compared a node against the health it would cost: <c>AutopilotPolicy</c> takes the only option on a
/// single-path map and abstains otherwise, so every real route decision went to the model, which was
/// given the graph but no rule about it.
///
/// The rule is the one <c>skills/sts2-mcp-player/references/strategy.md</c> already states, made
/// executable so it costs no model request:
/// <list type="bullet">
/// <item>Health is the budget. Above roughly 65% an Elite is the best value on the map -- it pays a
/// relic and more gold than a normal fight.</item>
/// <item>Below roughly 45% an Elite is a coin flip: prefer Rest, Shop or an Event, and prefer the path
/// with fewer forced fights.</item>
/// <item>A Rest in the last row before the boss is worth more than an early one.</item>
/// <item>Between two equally good nodes, take the one with more children: a row that funnels into one
/// node removes every later choice.</item>
/// </list>
/// A frame whose graph this build cannot read abstains, so a map this planner does not understand is
/// left to the model rather than guessed at.
/// </remarks>
internal static class RoutePlanner
{
    /// <summary>The chosen node, or null when this frame is not a route decision this planner can make.</summary>
    internal readonly record struct Pick(JevOption? Chosen, string Reason);

    /// <summary>Above this HP fraction an Elite is worth its risk.</summary>
    private const double EliteHpFloor = 0.65;

    /// <summary>Below this HP fraction an Elite is avoided even when it is the only non-Rest option.</summary>
    private const double HurtHpFloor = 0.45;

    internal static Pick Choose(string snapshotJson, List<JevOption> options)
    {
        var mapOptions = options
            .Where(option => string.Equals(option.Action, "choose_map_node", StringComparison.Ordinal)
                && option.OptionIndex is not null)
            .ToList();
        if (mapOptions.Count == 0)
        {
            return new Pick(null, "not a map decision");
        }

        if (!TryReadMap(snapshotJson, out var map))
        {
            return new Pick(null, "the map graph is not readable");
        }

        // One option is not a decision, and the autopilot already takes it without a request.
        if (mapOptions.Count == 1)
        {
            return new Pick(null, "a single-path map is the autopilot's step");
        }

        var hpFraction = map.MaxHp > 0 ? (double)map.Hp / map.MaxHp : 1.0;
        var best = (Option: (JevOption?)null, Score: double.NegativeInfinity, Reason: string.Empty);
        foreach (var option in mapOptions)
        {
            if (!map.Nodes.TryGetValue(option.OptionIndex!.Value, out var node))
            {
                continue;
            }

            var (score, reason) = ScoreNode(node, map, hpFraction);
            if (score > best.Score)
            {
                best = (option, score, reason);
            }
        }

        return best.Option != null
            ? new Pick(best.Option, best.Reason)
            : new Pick(null, "no node on this map is scoreable");
    }

    /// <summary>
    /// What one node is worth, and why. Higher is better; the scale is arbitrary but consistent, so
    /// only two nodes on the same frame are ever compared.
    /// </summary>
    private static (double Score, string Reason) ScoreNode(MapNode node, MapModel map, double hpFraction)
    {
        var type = node.Type;
        var score = 0.0;
        var reason = string.Empty;

        if (Is(type, "Elite"))
        {
            if (hpFraction >= EliteHpFloor)
            {
                // A relic plus more gold than a normal fight, and the health to pay for it.
                score = 100;
                reason = $"take the Elite at {hpFraction:P0} health: it pays a relic and more gold than a normal fight";
            }
            else if (hpFraction < HurtHpFloor)
            {
                score = -100;
                reason = $"avoid the Elite at {hpFraction:P0} health";
            }
            else
            {
                score = 10;
                reason = $"the Elite is a coin flip at {hpFraction:P0} health";
            }
        }
        else if (Is(type, "Rest", "Campfire"))
        {
            // Worth more the closer it is to the boss, because that is when the heal can be spent on
            // the fight that decides the act.
            var nearBoss = map.BossRow is { } boss && node.Row >= boss - 1;
            score = hpFraction < EliteHpFloor ? 80 : 45;
            score += nearBoss ? 20 : 0;
            reason = nearBoss
                ? "rest before the boss: the heal can be spent on it"
                : hpFraction < EliteHpFloor
                    ? $"rest at {hpFraction:P0} health"
                    : "rest to upgrade a card";
        }
        else if (Is(type, "Shop", "Merchant"))
        {
            // A shop is worth a detour when the gold covers card removal as well as a purchase.
            score = map.Gold >= 250 ? 70 : map.Gold >= 120 ? 40 : 5;
            reason = map.Gold >= 250
                ? $"shop with {map.Gold} gold: removal plus a purchase"
                : map.Gold >= 120
                    ? $"shop with {map.Gold} gold"
                    : "a shop this early costs nothing to walk past";
        }
        else if (Is(type, "Event", "Unknown", "?"))
        {
            score = hpFraction < HurtHpFloor ? 60 : 35;
            reason = hpFraction < HurtHpFloor
                ? $"an event instead of a fight at {hpFraction:P0} health"
                : "an event: no forced fight";
        }
        else if (Is(type, "Treasure", "Chest"))
        {
            score = 50;
            reason = "a chest costs no health";
        }
        else if (Is(type, "Monster", "Enemy", "Fight"))
        {
            score = hpFraction < HurtHpFloor ? 0 : 30;
            reason = hpFraction < HurtHpFloor
                ? $"a normal fight at {hpFraction:P0} health is still a fight"
                : "a normal fight";
        }
        else if (Is(type, "Boss"))
        {
            score = 0;
            reason = "the boss is the only way on";
        }
        else
        {
            // An unreadable node type keeps a neutral score rather than being skipped, so a new node
            // kind cannot make the whole map unscoreable.
            score = 20;
            reason = $"unknown node type '{type}'";
        }

        // A row that funnels into a single node removes every later choice, so a node with more
        // children is worth slightly more when everything else ties.
        score += Math.Min(node.Children, 3) * 2;
        return (score, reason);
    }

    private static bool Is(string type, params string[] names) =>
        names.Any(name => string.Equals(type, name, StringComparison.OrdinalIgnoreCase));

    /// <summary>The map as scoring needs it: the player's budget and every option's node.</summary>
    private readonly record struct MapModel(
        int Hp,
        int MaxHp,
        int Gold,
        int? BossRow,
        IReadOnlyDictionary<int, MapNode> Nodes);

    private readonly record struct MapNode(int Row, string Type, int Children);

    /// <summary>
    /// Reads the player's HP and gold and maps each option index to the node it would enter.
    /// </summary>
    /// <remarks>
    /// The compact view publishes <c>map.options[].i</c> with a line like "Elite (5,2)", and
    /// <c>map.nodes[]</c> with the same coordinates. The node's type is taken from the graph rather
    /// than parsed out of the line, because the line is localized text and the graph is the fact.
    /// </remarks>
    private static bool TryReadMap(string snapshotJson, out MapModel map)
    {
        map = default;
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            if (state.ValueKind != JsonValueKind.Object
                || !state.TryGetProperty("map", out var mapElement) || mapElement.ValueKind != JsonValueKind.Object
                || !mapElement.TryGetProperty("options", out var options) || options.ValueKind != JsonValueKind.Array)
            {
                return false;
            }

            if (!state.TryGetProperty("run", out var run) || run.ValueKind != JsonValueKind.Object
                || !TryReadHp(run, out var hp, out var maxHp))
            {
                return false;
            }

            var gold = TryReadInt(run, "gold", out var amount) ? amount : 0;

            // The graph, keyed by coordinate, so an option's line is only used to find its node.
            var byCoord = new Dictionary<string, (string Type, int Children)>(StringComparer.Ordinal);
            if (mapElement.TryGetProperty("nodes", out var nodes) && nodes.ValueKind == JsonValueKind.Array)
            {
                foreach (var node in nodes.EnumerateArray())
                {
                    if (node.ValueKind != JsonValueKind.Object
                        || !TryReadString(node, "coord", out var coord))
                    {
                        continue;
                    }

                    var type = TryReadString(node, "node_type", out var nodeType) ? nodeType : string.Empty;
                    var children = node.TryGetProperty("children", out var kids)
                        && kids.ValueKind == JsonValueKind.Array
                        ? kids.GetArrayLength()
                        : 0;
                    byCoord[coord] = (type, children);
                }
            }

            int? bossRow = null;
            if (TryReadString(mapElement, "boss_node", out var bossCoord))
            {
                bossRow = ParseRow(bossCoord);
            }

            var optionNodes = new Dictionary<int, MapNode>();
            foreach (var option in options.EnumerateArray())
            {
                if (option.ValueKind != JsonValueKind.Object
                    || !TryReadInt(option, "i", out var index))
                {
                    continue;
                }

                // The coordinate is the last "(row,col)" in the line; the graph is authoritative for
                // the type, and the line supplies the coordinate the graph is keyed by.
                var coord = CoordOf(option);
                if (coord == null)
                {
                    // No coordinate and no graph entry: this option cannot be placed on the map, so
                    // there is nothing to weigh. Leaving it out makes the whole frame abstain when no
                    // option can be placed, which is the safe answer -- the model still has the graph.
                    continue;
                }

                if (byCoord.TryGetValue(coord, out var known))
                {
                    optionNodes[index] = new MapNode(ParseRow(coord) ?? 0, known.Type, known.Children);
                    continue;
                }

                // A graph entry is missing for this coordinate (a minimal frame): fall back to the
                // type word in the line.
                optionNodes[index] = new MapNode(ParseRow(coord) ?? 0, TypeOfLine(option), 0);
            }

            if (optionNodes.Count == 0)
            {
                return false;
            }

            map = new MapModel(hp, maxHp, gold, bossRow, optionNodes);
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    /// <summary>The "(row,col)" coordinate inside an option's line, or null when there is none.</summary>
    private static string? CoordOf(JsonElement option)
    {
        if (!TryReadString(option, "line", out var line))
        {
            return null;
        }

        var close = line.LastIndexOf(')');
        var open = close > 0 ? line.LastIndexOf('(', close) : -1;
        if (open < 0 || close <= open)
        {
            return null;
        }

        var inner = line[(open + 1)..close].Trim();
        return inner.Count(c => c == ',') == 1 ? inner : null;
    }

    /// <summary>The node type word in an option's line ("Elite (5,2)" -> "Elite").</summary>
    private static string TypeOfLine(JsonElement option)
    {
        if (!TryReadString(option, "line", out var line))
        {
            return string.Empty;
        }

        var open = line.IndexOf('(');
        return (open > 0 ? line[..open] : line).Trim();
    }

    private static int? ParseRow(string? coord)
    {
        if (string.IsNullOrEmpty(coord))
        {
            return null;
        }

        var comma = coord.IndexOf(',');
        return comma > 0 && int.TryParse(coord[..comma], out var row) ? row : null;
    }

    private static bool TryReadHp(JsonElement owner, out int hp, out int maxHp)
    {
        hp = 0;
        maxHp = 0;
        if (TryReadInt(owner, "current_hp", out var current) && TryReadInt(owner, "max_hp", out maxHp))
        {
            hp = current;
            return true;
        }

        if (!owner.TryGetProperty("hp", out var element) || element.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        var parts = (element.GetString() ?? string.Empty).Split('/');
        return parts.Length == 2 && int.TryParse(parts[0], out hp) && int.TryParse(parts[1], out maxHp);
    }

    private static bool TryReadString(JsonElement owner, string name, out string value)
    {
        value = string.Empty;
        if (owner.TryGetProperty(name, out var element) && element.ValueKind == JsonValueKind.String)
        {
            value = element.GetString() ?? string.Empty;
            return value.Length > 0;
        }

        return false;
    }

    private static bool TryReadInt(JsonElement owner, string name, out int value)
    {
        value = 0;
        return owner.TryGetProperty(name, out var element)
            && element.ValueKind == JsonValueKind.Number
            && element.TryGetInt32(out value);
    }
}
