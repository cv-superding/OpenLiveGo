namespace STS2AIAgent.Game;

/// <summary>
/// The combat payloads: the frame's player, hand, enemies and readiness.
/// </summary>
/// <remarks>
/// Split out of <c>GameStateService.Payloads.cs</c> when that file reached its line budget. These are
/// one subject -- everything a single combat frame states -- so they moved together rather than by
/// whichever happened to be nearest the end.
/// </remarks>
internal sealed class CombatHandCardPayload
{
    public int index { get; init; }

    public string card_id { get; init; } = string.Empty;

    public string name { get; init; } = string.Empty;

    public bool upgraded { get; init; }

    public string target_type { get; init; } = string.Empty;

    public bool requires_target { get; init; }

    public string? target_index_space { get; init; }

    public int[] valid_target_indices { get; init; } = Array.Empty<int>();

    public bool costs_x { get; init; }

    public bool star_costs_x { get; init; }

    public int energy_cost { get; init; }

    public int star_cost { get; init; }

    public string rules_text { get; init; } = string.Empty;

    public string resolved_rules_text { get; init; } = string.Empty;

    public CardDynamicValuePayload[] dynamic_values { get; init; } = Array.Empty<CardDynamicValuePayload>();

    /// <summary>
    /// What this card would actually deal to each enemy it can hit, from the game's own preview.
    /// </summary>
    /// <remarks>
    /// Empty when the game states no damage variable, or when the card's targets are not guaranteed
    /// (random-target and self-damage cards). Omitted rather than guessed: a phantom number here would
    /// be read as a guaranteed kill.
    /// </remarks>
    public CombatCardDamagePreviewPayload[] damage_preview { get; init; } = Array.Empty<CombatCardDamagePreviewPayload>();
    /// <summary>
    /// The block this card would actually grant, from the game's own preview, or null when it grants none.
    /// </summary>
    /// <remarks>
    /// Null is "this card grants no block"; a positive number is the real amount, with Dexterity and
    /// any other modifier applied. Damage had a preview and block did not, so a block decision read the
    /// rules-text number and understated the defence a board with Dexterity offers.
    /// </remarks>
    public int? block_preview { get; init; }


    public bool playable { get; init; }

    public bool can_play_result { get; init; }

    public string? unplayable_reason { get; init; }

    public string? unplayable_reason_raw { get; init; }

    public string? unplayable_preventer_id { get; init; }

    public string? unplayable_preventer_type { get; init; }
}
internal sealed class CombatEnemyPayload
{
    public int index { get; init; }

    public string enemy_id { get; init; } = string.Empty;

    public string name { get; init; } = string.Empty;

    public int current_hp { get; init; }

    public int max_hp { get; init; }

    public int? base_max_hp { get; init; }

    public int block { get; init; }

    public bool is_alive { get; init; }

    public bool is_hittable { get; init; }

    public CombatPowerPayload[] powers { get; init; } = Array.Empty<CombatPowerPayload>();

    public string? intent { get; init; }

    public string? move_id { get; init; }

    public CombatEnemyIntentPayload[] intents { get; init; } = Array.Empty<CombatEnemyIntentPayload>();
}
internal sealed class CombatEnemyIntentPayload
{
    public int index { get; init; }

    public string intent_type { get; init; } = string.Empty;

    public string? label { get; init; }

    public int? damage { get; init; }

    public int? hits { get; init; }

    public int? total_damage { get; init; }

    public int? status_card_count { get; init; }
}
internal sealed class CombatLethalRiskPayload
{
    public string risk_id { get; init; } = string.Empty;

    public string source { get; init; } = string.Empty;

    public bool will_kill_player { get; init; }

    public string reason { get; init; } = string.Empty;

    public int? incoming_damage { get; init; }

    public int? damage_after_block { get; init; }

    public int? player_hp { get; init; }

    public int? player_block { get; init; }

    public string? power_id { get; init; }

    public int? power_amount { get; init; }
}
internal sealed class CombatPowerPayload
{
    public int index { get; init; }

    public string power_id { get; init; } = string.Empty;

    public string name { get; init; } = string.Empty;

    public int? amount { get; init; }

    /// <summary>
    /// The native UI counter, which can differ from <see cref="amount"/>. Hardened Shell shows the
    /// remaining damage budget this turn, not a count of remaining hits. Null means it could not be
    /// read; it is never inferred from <see cref="amount"/>.
    /// </summary>
    public int? display_amount { get; init; }

    public bool is_debuff { get; init; }

    public string? description { get; init; }
}

/// <summary>One of the Fool's arrow slots (game v0.113.0).</summary>
internal sealed class CombatArrowPayload
{
    public int index { get; init; }

    /// <summary>retrieved / away / destroyed.</summary>
    public string status { get; init; } = string.Empty;

    public bool available { get; init; }

    /// <summary>Legacy wire field, false in the supported game builds.</summary>
    public bool destroy_after_impaled { get; init; }
}

/// <summary>
/// The Fool's per-turn melody counters (game v0.113.0): which song tags the player has already played
/// this turn. Melody cards combine when several tags were played.
/// </summary>
internal sealed class CombatMelodyPayload
{
    public bool wah_played { get; init; }

    public bool cho_played { get; init; }

    public bool ki_played { get; init; }

    /// <summary>Distinct tags played (0-3).</summary>
    public int melodies_this_turn { get; init; }

    /// <summary>Melody cards played this turn; a card with several tags still counts once.</summary>
    public int melody_cards_this_turn { get; init; }
}
internal sealed class CombatPetPayload
{
    public int index { get; init; }

    public string pet_id { get; init; } = string.Empty;

    public string name { get; init; } = string.Empty;

    public int current_hp { get; init; }

    public int max_hp { get; init; }

    public int block { get; init; }

    public CombatPowerPayload[] powers { get; init; } = Array.Empty<CombatPowerPayload>();
}
internal sealed class CombatOrbPayload
{
    public int slot_index { get; init; }

    public string orb_id { get; init; } = string.Empty;

    public string name { get; init; } = string.Empty;

    public decimal passive_value { get; init; }

    public decimal evoke_value { get; init; }

    public bool is_front { get; init; }
}
internal sealed class CombatPlayerPayload
{
    public int current_hp { get; init; }

    public int max_hp { get; init; }

    public int block { get; init; }

    public int energy { get; init; }

    public int stars { get; init; }

    public int focus { get; init; }

    public CombatPowerPayload[] powers { get; init; } = Array.Empty<CombatPowerPayload>();

    public int base_orb_slots { get; init; }

    public int orb_capacity { get; init; }

    public int empty_orb_slots { get; init; }

    public CombatOrbPayload[] orbs { get; init; } = Array.Empty<CombatOrbPayload>();

    public CombatPetPayload[] pets { get; init; } = Array.Empty<CombatPetPayload>();

    public bool pet_missing { get; init; }

    public int cards_played_this_turn { get; init; }

    public int attacks_played_this_turn { get; init; }

    public int skills_played_this_turn { get; init; }
}
internal sealed class CombatPlayerSummaryPayload
{
    public string player_id { get; init; } = string.Empty;

    public int slot_index { get; init; }

    public bool is_local { get; init; }

    public bool is_connected { get; init; }

    public string character_id { get; init; } = string.Empty;

    public string character_name { get; init; } = string.Empty;

    public int current_hp { get; init; }

    public int max_hp { get; init; }

    public int block { get; init; }

    public int energy { get; init; }

    public int stars { get; init; }

    public int focus { get; init; }

    public bool is_alive { get; init; }
}
internal sealed class CombatActionReadinessPayload
{
    public bool can_use_combat_actions { get; init; }

    public string reason { get; init; } = string.Empty;

    public bool actions_settled { get; init; }

    public string? running_action_type { get; init; }

    public string? ready_action_type { get; init; }

    public bool modal_open { get; init; }

    public string? modal_type { get; init; }

    public bool player_actions_disabled { get; init; }

    public bool is_paused { get; init; }

    public bool local_ready_to_end_turn { get; init; }

    public bool all_players_ready_to_end_turn { get; init; }

    public bool ending_turn_phase_one { get; init; }

    public bool ending_turn_phase_two { get; init; }

    public string? end_turn_kick { get; init; }

    public bool combat_in_progress { get; init; }

    public bool combat_over_or_ending { get; init; }

    public string? combat_room_mode { get; init; }

    public bool? hand_in_card_play { get; init; }

    public bool? hand_in_card_selection { get; init; }

    public string? hand_mode { get; init; }

    public bool local_turn_ready { get; init; }

    public bool snapshot_stable { get; init; }

    public bool player_action_phase { get; init; }
}
