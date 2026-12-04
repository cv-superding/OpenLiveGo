using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.Entities.RestSite;
using MegaCrit.Sts2.Core.Events;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Multiplayer.Game;
using MegaCrit.Sts2.Core.Rooms;
using MegaCrit.Sts2.Core.Runs;

namespace STS2AIAgent.Game;

internal static partial class GameStateService
{
    /// <summary>
    /// The rest options for the local player, falling back to the player-scoped overload.
    /// </summary>
    /// <remarks>
    /// <c>GetLocalOptions()</c> resolves <c>LocalPlayer</c>, which is
    /// <c>_playerCollection.GetPlayer(_localPlayerId)</c>. When that id does not resolve -- and on this
    /// single-player build it can fail while the room is still entering -- the call returns an empty
    /// list, and an empty list is indistinguishable from "this rest site offers nothing". The
    /// player-scoped overload takes the same index path (<c>GetPlayerSlotIndex</c>) and does not read
    /// <c>_localPlayerId</c>, so it answers whenever the run state does. Evidence: the 2026-11-02 run
    /// picked <c>choose_rest_option</c> and then saw an empty <c>rest.options</c> one frame later.
    /// </remarks>
    private static IReadOnlyList<RestSiteOption>? ResolveRestOptions(Player? localPlayer)
    {
        var synchronizer = RunManager.Instance.RestSiteSynchronizer;
        if (localPlayer != null)
        {
            var scoped = synchronizer.GetOptionsForPlayer(localPlayer);
            if (scoped is { Count: > 0 })
            {
                return scoped;
            }
        }

        return synchronizer.GetLocalOptions();
    }

    /// <summary>The event the local player is in, falling back to the player-scoped overload.</summary>
    /// <remarks>Same failure mode as <see cref="ResolveRestOptions"/>: <c>GetLocalEvent()</c> forwards
    /// through <c>LocalPlayer</c>, so a null local player makes the event invisible and the whole
    /// option list vanishes.</remarks>
    private static EventModel? ResolveLocalEvent()
    {
        var synchronizer = RunManager.Instance.EventSynchronizer;
        var localPlayer = GetLocalPlayer(RunManager.Instance.DebugOnlyGetState());
        if (localPlayer != null)
        {
            var scoped = synchronizer.GetEventForPlayer(localPlayer);
            if (scoped != null)
            {
                return scoped;
            }
        }

        return synchronizer.GetLocalEvent();
    }

    /// <summary>Rest options for the acting player, for the action executor.</summary>
    internal static IReadOnlyList<RestSiteOption>? ResolveRestOptionsForAction() =>
        ResolveRestOptions(GetLocalPlayer(RunManager.Instance.DebugOnlyGetState()));

    /// <summary>The acting player's event, for the action executor.</summary>
    internal static EventModel? ResolveLocalEventForAction() => ResolveLocalEvent();

    /// <summary>
    /// Chooses a rest option for the local player, preferring the player-scoped overload.
    /// </summary>
    /// <remarks>
    /// <c>ChooseLocalOption</c> resolves the same <c>LocalPlayer</c> that the read path could not, so
    /// routing the write through the player-scoped <c>ChooseOption</c> keeps the read and the write
    /// agreeing on which player they are talking about. That overload is not public, so it goes
    /// through the reflection registry like every other non-public game member; a build that renames
    /// it is reported on <c>GET /health</c> instead of silently falling back to the broken path.
    /// </remarks>
    internal static Task<bool> ChooseRestOption(int optionIndex)
    {
        var synchronizer = RunManager.Instance.RestSiteSynchronizer;
        var localPlayer = GetLocalPlayer(RunManager.Instance.DebugOnlyGetState());
        var choose = localPlayer == null
            ? null
            : ReflectedGameMembers.Method(typeof(RestSiteSynchronizer), "ChooseOption");
        if (choose != null)
        {
            return choose.Invoke(synchronizer, new object[] { localPlayer!, optionIndex }) as Task<bool>
                ?? Task.FromResult(false);
        }

        return synchronizer.ChooseLocalOption(optionIndex);
    }

    /// <summary>Chooses an event option for the local player, preferring the player-scoped overload.</summary>
    internal static void ChooseEventOption(int optionIndex)
    {
        var synchronizer = RunManager.Instance.EventSynchronizer;
        var localPlayer = GetLocalPlayer(RunManager.Instance.DebugOnlyGetState());
        var choose = localPlayer == null
            ? null
            : ReflectedGameMembers.Method(typeof(EventSynchronizer), "ChooseOptionForEvent");
        if (choose != null)
        {
            choose.Invoke(synchronizer, new object[] { localPlayer!, optionIndex });
            return;
        }

        synchronizer.ChooseLocalOption(optionIndex);
    }
}
