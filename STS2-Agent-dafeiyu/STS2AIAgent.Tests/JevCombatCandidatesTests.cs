using System.Text.Json;
using System.Text.Json.Nodes;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>Real helper tests: a single proven basic play may suppress only end_turn.</summary>
internal static class JevCombatCandidatesTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        foreach (var test in new (string Name, Action Body)[]
        {
            ("StrikeWitnessPreservesEveryOtherOption", StrikeWitnessPreservesEveryOtherOption),
            ("DefendNeedsUncoveredKnownIncoming", DefendNeedsUncoveredKnownIncoming),
            ("ExactLocalizedEffectsAndUpgrades", ExactLocalizedEffectsAndUpgrades),
            ("RejectsPartialConditionalAndMultiEffects", RejectsPartialConditionalAndMultiEffects),
            ("RequiresRealPlayableAffordableCandidate", RequiresRealPlayableAffordableCandidate),
            ("RequiresValidLivingEnemyTarget", RequiresValidLivingEnemyTarget),
            ("UnknownOrReactivePowersAbstain", UnknownOrReactivePowersAbstain),
            ("OnlyKnownNonReactiveRelicIds", OnlyKnownNonReactiveRelicIds),
            ("PenaltyAndUnknownHandMechanicsAbstain", PenaltyAndUnknownHandMechanicsAbstain),
            ("BashCanCoexistButNeverWitness", BashCanCoexistButNeverWitness),
            ("UnknownIntentsNeverBecomeZero", UnknownIntentsNeverBecomeZero),
            ("KnownMultiHitIncomingAndOverflow", KnownMultiHitIncomingAndOverflow),
            ("MissingMalformedAndNonCombatAbstain", MissingMalformedAndNonCombatAbstain),
            ("NoWitnessNeverRemovesEndTurn", NoWitnessNeverRemovesEndTurn)
        })
            yield return ("JevCombatCandidates." + test.Name, () => Task.Run(test.Body));
    }

    public static void StrikeWitnessPreservesEveryOtherOption()
    {
        var state = State();
        state["combat"]!["player"]!["hp"] = "1/80"; // A witness is not a one-action survival simulator.
        var options = Options();
        options.Insert(1, new JevOption { Id = "potion", Action = "use_potion", Description = "keep me" });
        options.Add(new JevOption { Id = "other-end", Action = "end_turn", Description = "end again" });
        var filtered = Filter(state, options);
        Assert.Equal("strike, potion, defend", string.Join(", ", filtered.Select(option => option.Id)));
        Assert.Equal(5, options.Count, "the caller's list is not mutated");
        Assert.True(ReferenceEquals(options[0], filtered[0]));
        Assert.True(ReferenceEquals(options[1], filtered[1]));
        Assert.True(ReferenceEquals(options[2], filtered[2]));
    }

    public static void DefendNeedsUncoveredKnownIncoming()
    {
        var options = new List<JevOption> { Options()[1], Options()[2] };
        Assert.Equal(1, Filter(State(), options).Count);
        foreach (var block in new[] { 12, 13 })
        {
            var state = State();
            state["combat"]!["player"]!["block"] = block;
            Unchanged(state, options);
        }
        var noAttack = State();
        noAttack["combat"]!["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"Defend","damage":null,"hits":null,"total_damage":null}]""");
        Unchanged(noAttack, options);
    }

    public static void ExactLocalizedEffectsAndUpgrades()
    {
        foreach (var line in new[] { "Strike [1费]：Deal 9 damage.", "打击+ [1费]：造成9点伤害。", "Strike [1费] 6 dmg" })
        {
            var state = State();
            state["combat"]!["hand"]![0]!["line"] = line;
            Assert.Equal(2, Filter(state, Options()).Count, line);
        }
        foreach (var line in new[] { "Defend+ [1费]：Gain 8 Block.", "防御 [1费]：获得5点格挡。", "Defend [1费] 5 block" })
        {
            var state = State();
            state["combat"]!["hand"]![1]!["line"] = line;
            Assert.Equal(1, Filter(state, new() { Options()[1], Options()[2] }).Count, line);
        }
    }

    public static void RejectsPartialConditionalAndMultiEffects()
    {
        foreach (var line in new[]
        {
            "Strike [1费] Deal 0 damage.", "Strike [1费] Deal 2147483648 damage.",
            "Strike [1费] Deal 6 damage. Draw a card.", "Strike [1费] Deal 6 damage twice.",
            "Strike [1费] If vulnerable, deal 6 damage.", "Strike [1费] Deal 6 damage to all enemies.",
            "Strike [1费] Lose 3 HP. Deal 6 damage.", "Strike [1费] Deal 6 damage.\nGain 1 energy.",
            "Strike [X费] Deal 6 damage.", "Strike [0费] Deal 6 damage.",
            "Strike [1费] Deal -6 damage.", "Strike [1费] Deal 6.5 damage.",
            "Strike [1费] 造成6点伤害，失去3点生命。", "Strike Deal 6 damage.",
            "Strike [1费] Deal 6 damage.\n"
        })
        {
            var state = State();
            state["combat"]!["hand"]![0]!["line"] = line;
            Unchanged(state, new() { Options()[0], Options()[2] });
        }
        var defend = State();
        defend["combat"]!["hand"]![1]!["line"] = "Defend [1费] Gain 5 Block. Exhaust.";
        Unchanged(defend, new() { Options()[1], Options()[2] });
    }

    public static void RequiresRealPlayableAffordableCandidate()
    {
        foreach (var (field, json) in new[]
        {
            ("playable", "false"), ("playable", "null"), ("energy_cost", "4"), ("energy_cost", "-1"),
            ("energy_cost", "null"), ("energy_cost", "\"1\""), ("star_cost", "1"), ("star_cost", "null"),
            ("keywords", "[\"Exhaust\"]"), ("mods", "[\"enchanted\"]"), ("mods", "null"),
            ("keywords", "null"), ("card_id", "\"BASH\""), ("i", "null")
        })
        {
            var state = State();
            state["combat"]!["hand"]![0]![field] = JsonNode.Parse(json);
            Unchanged(state, new() { Options()[0], Options()[2] });
        }
        var absentCandidate = new List<JevOption> { Options()[2] };
        Unchanged(State(), absentCandidate);
        var wrongCard = Options()[0] with { CardIndex = 99 };
        Unchanged(State(), new() { wrongCard, Options()[2] });
    }

    public static void RequiresValidLivingEnemyTarget()
    {
        foreach (var (field, json) in new[]
        {
            ("block", "6"), ("block", "7"), ("block", "null"), ("block", "-1"),
            ("hp", "\"0/20\""), ("hp", "\"?\""), ("hp", "\"20/10\""),
            ("alive", "false"), ("alive", "null"), ("hittable", "false"), ("i", "8")
        })
        {
            var state = State();
            state["combat"]!["enemies"]![0]![field] = JsonNode.Parse(json);
            Unchanged(state, new() { Options()[0], Options()[2] });
        }
        foreach (var targets in new[] { "[]", "[8]", "null", "[7,\"bad\"]" })
        {
            var state = State();
            state["combat"]!["hand"]![0]!["targets"] = JsonNode.Parse(targets);
            Unchanged(state, new() { Options()[0], Options()[2] });
        }
        Unchanged(State(), new() { Options()[0] with { TargetIndex = null }, Options()[2] });
        Unchanged(State(), new() { Options()[1] with { TargetIndex = 7 }, Options()[2] });
    }

    public static void UnknownOrReactivePowersAbstain()
    {
        foreach (var powers in new[] { "null", "[\"STRENGTH 1\"]", "[\"THORNS 3\"]", "[{}]" })
        {
            var player = State();
            player["combat"]!["player"]!["powers"] = JsonNode.Parse(powers);
            Unchanged(player);
            var enemy = State();
            enemy["combat"]!["enemies"]![0]!["powers"] = JsonNode.Parse(powers);
            Unchanged(enemy);
        }
        var unknownOther = State();
        unknownOther["combat"]!["enemies"]!.AsArray().Add(JsonNode.Parse("""{"i":8,"hp":"20/20","block":0,"alive":true,"powers":["THORNS 3"],"intents":[{"intent_type":"Defend"}]}"""));
        Unchanged(unknownOther);
    }

    public static void OnlyKnownNonReactiveRelicIds()
    {
        foreach (var ids in new[] { "[]", "[\"BURNING_BLOOD\"]" })
        {
            var state = State();
            state["run"]!["relic_ids"] = JsonNode.Parse(ids);
            state["run"]!["relics"] = ids == "[]" ? new JsonArray() : new JsonArray("燃烧之血");
            Assert.Equal(2, Filter(state, Options()).Count);
        }
        foreach (var ids in new[] { "null", "[\"PEN_NIB\"]", "[\"BURNING_BLOOD\",\"UNKNOWN\"]", "[{}]" })
        {
            var state = State();
            state["run"]!["relic_ids"] = JsonNode.Parse(ids);
            Unchanged(state);
        }
        var namesOnly = State();
        namesOnly["run"]!.AsObject().Remove("relic_ids");
        namesOnly["run"]!["relics"] = new JsonArray("Burning Blood");
        Unchanged(namesOnly);
        var inconsistent = State();
        inconsistent["run"]!["relics"] = new JsonArray("unidentified");
        Unchanged(inconsistent);
    }

    public static void PenaltyAndUnknownHandMechanicsAbstain()
    {
        foreach (var id in new[] { "PAIN", "NORMALITY", "UNKNOWN_CURSE", "UNKNOWN" })
        {
            var state = State();
            state["combat"]!["hand"]!.AsArray().Add(JsonNode.Parse($$"""{"i":2,"card_id":"{{id}}","line":"?","playable":false,"keywords":[],"mods":[]}"""));
            Unchanged(state);
        }
    }

    public static void BashCanCoexistButNeverWitness()
    {
        var state = State();
        state["combat"]!["hand"]!.AsArray().Add(JsonNode.Parse("""{"i":2,"card_id":"BASH","line":"Bash [2费]：Deal 8 damage. Apply 2 Vulnerable.","energy_cost":2,"star_cost":0,"playable":true,"targets":[7],"keywords":["Vulnerable"],"mods":[]}"""));
        Assert.Equal(2, Filter(state, Options()).Count);
        Unchanged(state, new() { Options()[0] with { CardIndex = 2 }, Options()[2] });
        state["combat"]!["hand"]![1]!["keywords"] = new JsonArray("格挡");
        Assert.Equal(1, Filter(state, new() { Options()[1], Options()[2] }).Count);
    }

    public static void UnknownIntentsNeverBecomeZero()
    {
        foreach (var intents in new[]
        {
            "null", "[]", "[{}]", "[{\"intent_type\":\"Unknown\",\"total_damage\":0}]",
            "[{\"intent_type\":\"Attack\",\"damage\":null,\"hits\":1,\"total_damage\":null}]",
            "[{\"intent_type\":\"Attack\",\"damage\":6,\"hits\":null,\"total_damage\":null}]",
            "[{\"intent_type\":\"Defend\",\"total_damage\":9}]",
            "[{\"intent_type\":\"Attack\",\"damage\":6,\"hits\":2,\"total_damage\":1}]"
        })
        {
            var state = State();
            state["combat"]!["enemies"]![0]!["intents"] = JsonNode.Parse(intents);
            Unchanged(state);
        }
    }

    public static void KnownMultiHitIncomingAndOverflow()
    {
        var state = State();
        state["combat"]!["player"]!["block"] = 7;
        state["combat"]!["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"Attack","damage":4,"hits":2,"total_damage":null}]""");
        Assert.Equal(1, Filter(state, new() { Options()[1], Options()[2] }).Count);
        state["combat"]!["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"Attack","damage":2147483647,"hits":2,"total_damage":null}]""");
        Unchanged(state);
    }

    public static void MissingMalformedAndNonCombatAbstain()
    {
        foreach (var path in new[]
        {
            "combat", "run", "run.relic_ids", "combat.hand", "combat.enemies", "combat.player.hp",
            "combat.player.block", "combat.player.energy", "combat.player.powers", "combat.enemies.0.powers",
            "combat.enemies.0.intents", "combat.hand.0.mods", "combat.hand.0.keywords", "combat.hand.0.targets"
        })
        {
            var state = State();
            var parts = path.Split('.');
            JsonNode parent = state;
            foreach (var part in parts[..^1]) parent = parent is JsonArray array ? array[int.Parse(part)]! : parent[part]!;
            parent.AsObject().Remove(parts[^1]);
            Unchanged(state);
        }
        foreach (var json in new[] { "null", "[]", "{}", "{\"screen\":\"MAP\"}" })
            Unchanged(JsonNode.Parse(json));
        var nonCombat = State();
        nonCombat["screen"] = "MAP";
        Unchanged(nonCombat);
        var hp = State();
        hp["combat"]!["player"]!["hp"] = "80/80 trailing";
        Unchanged(hp);
    }

    public static void NoWitnessNeverRemovesEndTurn()
    {
        Unchanged(State(), new() { Options()[2] });
        var onlyCards = new List<JevOption> { Options()[0], Options()[1] };
        Unchanged(State(), onlyCards);
        var state = State();
        state["combat"]!["enemies"]![0]!["block"] = 6;
        state["combat"]!["player"]!["block"] = 12;
        Unchanged(state);
    }

    private static void Unchanged(JsonNode? state, List<JevOption>? options = null)
    {
        options ??= Options();
        var filtered = Filter(state, options);
        Assert.True(ReferenceEquals(options, filtered), "unproven frames return the original candidate list");
        Assert.Equal(options.Count, filtered.Count);
    }

    private static List<JevOption> Filter(JsonNode? state, List<JevOption> options)
    {
        using var document = JsonDocument.Parse(state?.ToJsonString() ?? "null");
        return JevCombatCandidates.Filter(document.RootElement, options);
    }

    private static List<JevOption> Options() => new()
    {
        new() { Id = "strike", Action = "play_card", CardIndex = 0, TargetIndex = 7, Description = "strike" },
        new() { Id = "defend", Action = "play_card", CardIndex = 1, Description = "defend" },
        new() { Id = "end", Action = "end_turn", Description = "end_turn" }
    };

    private static JsonNode State() => JsonNode.Parse("""
    {
      "screen":"COMBAT", "run":{"relics":[],"relic_ids":[]},
      "combat":{
        "player":{"hp":"80/80","block":0,"energy":3,"powers":[]},
        "enemies":[{"i":7,"hp":"20/20","block":0,"alive":true,"hittable":true,"powers":[],
          "intents":[{"intent_type":"Attack","damage":6,"hits":2,"total_damage":12}]}],
        "hand":[
          {"i":0,"card_id":"STRIKE_IRONCLAD","line":"Strike [1费]：Deal 6 damage.","energy_cost":1,"star_cost":0,"playable":true,"targets":[7],"keywords":[],"mods":[]},
          {"i":1,"card_id":"DEFEND_IRONCLAD","line":"Defend [1费]：Gain 5 Block.","energy_cost":1,"star_cost":0,"playable":true,"targets":[],"keywords":[],"mods":[]}
        ]
      }
    }
    """)!;
}
