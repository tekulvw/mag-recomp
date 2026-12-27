/* The game controls adapter's guest layout for the retail v1.0 engine image: every fixed guest
 * address, vtable, descriptor, caller return address and record offset the adapter reads
 * (docs/native-controls.md, section 2). Include it only through mag_game_controls_layout.h, which
 * selects the table of the image being built; another image gets its own table, qualified with
 * its own evidence, never these values.
 *
 * Two parts, each included once: the scalars below for every unit, and the guest readers' vtable
 * and element tables for the unit that defines MAG_GAME_CONTROLS_LAYOUT_TABLES (the readers). */
#ifndef MAG_GAME_CONTROLS_LAYOUT_V1_SCALARS
#define MAG_GAME_CONTROLS_LAYOUT_V1_SCALARS
// UI routes (5.4, 5.5): the UI manager's packages and elements are qualified for this image.
#define MAG_GAME_CONTROLS_UI_ROUTES 1
#include "mag_game_controls_mouse_aim.h"
#include <cstdint>

namespace mag_guest {
// ---- Fixed objects (2.1) ----
constexpr uint32_t ObjectManager = 0x01FB3D90, ActorPoolPointer = 0x01D39078;
constexpr uint32_t InputManager = 0x01FB8E60, UiManager = 0x01FB82C0;
constexpr uint32_t PauseState = 0x01DC8100, ProcessingState = 0x01DB3B18;
constexpr uint32_t UiHandler = UiManager + 0x28;
// Object manager +0x44: the local actor handle (u16 index << 16 | u16 generation).
constexpr uint32_t ObjectManagerLocalActor = 0x44;
// The actor pool: actor i is the u32 at pool + ActorPoolSlots + 4 * i.
constexpr uint32_t ActorPoolSlots = 0x28;
// Input manager: registered handler list head, and the channel value floats.
constexpr uint32_t InputManagerHandlers = 0x2C, InputManagerChannels = 0x7E0;
// UI manager: its package vector (begin, end).
constexpr uint32_t UiManagerPackagesBegin = 0x88, UiManagerPackagesEnd = 0x8C;
// Pause state: zero when not paused.
constexpr uint32_t PauseStatePaused = 0x9C0;
// Input processing state: the handler being processed, and whether its removal is deferred.
constexpr uint32_t ProcessingCurrent = 0x2F0, ProcessingDeferred = 0x2F4;
// The application state machine (5.4). Not qualified on this image, so never read: a zero address.
// The adapter's synthetic tests build once more with MAG_GAME_CONTROLS_TEST_ROUND_RESULTS, at
// synthetic addresses, to cover the rule (docs/native-controls.md, 11).
#if defined(MAG_GAME_CONTROLS_TEST_ROUND_RESULTS)
constexpr uint32_t AppStatePointer = 0x10090000, AppStateMachineVtable = 0x10091000;
#else
constexpr uint32_t AppStatePointer = 0, AppStateMachineVtable = 0;
#endif
constexpr uint32_t AppStateCurrent = 4, AppStatePostgame = 9;

// ---- Vtables, descriptors and movement states (2.2) ----
constexpr uint32_t BaseHandlerVtable = 0x01A57350;
// A handler vtable's slots holding its update and control-callback descriptors.
constexpr uint32_t HandlerUpdateSlot = 8, HandlerCallbackSlot = 12;
// Movement states are named by (id, vtable) pairs.
constexpr bool StateIdsQualified = true;
// The movement state a local player has before the first spawn of a match: the pre-battle lobby
// and the first deploy screen (docs/native-controls.md, 2.2). Never seen once the player spawned.
constexpr uint8_t PreSpawnStateId = 0;
constexpr uint32_t PreSpawnStateVtable = 0x01A6CE38;
// The respawn screens after a death (docs/native-controls.md, 2.2): menus like the pre-spawn screens.
constexpr uint8_t AwaitingSpawnStateId = 20;
constexpr uint32_t AwaitingSpawnStateVtable = 0x01A6C2F8;
// The downed state after a death, until the respawn screens start (docs/native-controls.md, 2.2):
// the player's handler reads Bleed out there.
constexpr uint8_t DownedStateId = 7;
constexpr uint32_t DownedStateVtable = 0x01A6D5B8;
constexpr uint32_t BaseUpdateEntry = 0x003A2C84, SharedToc = 0x01B35B20;
// The camera classes whose aim assist follows the policy (2.4, 7.6): the character camera only. This
// image's other character cameras are not qualified, so assist stays native there.
constexpr uint32_t AssistCameraVtables[] = {0x01A644E0};
constexpr uint32_t CameraTarget = 0x22C, CameraAssistRecord = 0x1A0;
// Caller return addresses of the two angle-rate helpers (section 3).
constexpr uint64_t BasicYawCaller = 0x0061E7B4, SprintYawCaller = 0x00675CF0, SprintPitchCaller = 0x00676D78;
// The register holding the actor at SprintPitchDamage (section 3).
constexpr int SprintPitchDamageActor = 29;
// The UI manager's embedded handler is registered exactly once (5.5).
constexpr bool UiHandlerRegistered = true;
// Whether Change seats also reads Crouch/prone's keys while seated (2.3, 7.3 step 4). Not on this
// image: its seat prompts were not checked for it. The adapter's synthetic tests build once more with
// MAG_GAME_CONTROLS_TEST_SEAT_STANCE to cover the rule (docs/native-controls.md, 11).
#if defined(MAG_GAME_CONTROLS_TEST_SEAT_STANCE)
constexpr bool SeatChangeOnStance = true;
#else
constexpr bool SeatChangeOnStance = false;
#endif

// ---- Mounted gun (2.3, 7.5). The yaw stops and steering step await a live check. ----
constexpr bool SteerWeaponSeat = true, GunHasSkills = false;
constexpr uint32_t GunControllerState = 0x01FD4230, GunController = 0x01FD4244, GunControllerVtable = 0x01A70478;
constexpr uint32_t GunPointer = 0x01FD4248, GunHandler = 0x01FD424C, GunHandlerVtable = 0x01A704A0;
constexpr uint32_t GunVtable = 0x01A70300, GunOwner = 0xBC, GunVehicle = 0xA8;
constexpr uint32_t GunInvertState = 0x01FAFD40, GunInvert = 0x01FAFD59, GunMotionController = 0;
constexpr GunAxisLayout GunYaw{
    .world = 0x330, .relative = 0x314, .low = 0x31C, .high = 0x320, .speed = 0x354, .top = 0x2A8, .ramp = 0x2A0,
    .push = 0x30C, .step = 0x324, .correction = 0x328,
    .plain_speed = 0x26C, .exponent = 0x2A4, .start_push = 0x280, .base_speed = 0x288};
constexpr GunAxisLayout GunPitch{
    .world = 0x350, .relative = 0x334, .low = 0x33C, .high = 0x340, .speed = 0x358, .top = 0x2FC, .ramp = 0x2F4,
    .push = 0x310, .step = 0x344, .correction = 0x348,
    .plain_speed = 0x2C0, .exponent = 0x2F8, .start_push = 0x2D4, .base_speed = 0x2DC};

// ---- Record fields (2.2) ----
// Actor fields.
constexpr uint32_t ActorYawInput = 0x184, ActorYawRequest = 0x188, ActorPitchInput = 0x18C;
constexpr uint32_t ActorController = 0x590, ActorLogic = 0x594, ActorState = 0x670, ActorRemote = 0x6B4;
// Movement state: its u8 id.
constexpr uint32_t StateId = 0x10;
// Handler fields.
constexpr uint32_t HandlerList = 4, HandlerPriority = 0x38, HandlerSlot = 0x3C, HandlerEnabled = 0x40;
constexpr uint32_t HandlerFixedMask = 0x44, HandlerMappedMask = 0x48;
constexpr uint32_t ControllerHandler = 12;
// Pad record: channels consumed by earlier handlers this poll.
constexpr uint32_t PadConsumed = 0x80;
// Control record fields (relative to the record, which is watched node +8).
constexpr uint32_t RecordToken = 0, RecordBinding = 4, RecordTuning = 8, RecordTuple = 0x0C;
// Tuning record fields.
constexpr uint32_t TuningCurve = 4, TuningLow = 8, TuningHigh = 0x0C, TuningEpsilon = 0x10, TuningThreshold = 0x14,
                   TuningPress = 0x18, TuningGap = 0x1C, TuningRepeat = 0x20, TuningInterval = 0x24,
                   TuningRefocus = 0x28;
// UI package: its flags; its element records (stride, element pointer); an element's properties
// pointer and the properties' active flags.
constexpr uint32_t PackageFlags = 0x40, ElementRecordStride = 0x28, ElementRecordElement = 0x24;
constexpr uint32_t ElementProperties = 0x50, PropertiesActive = 0x40;
// Camera assist record (2.2): the friction and adhesion target handles, the friction scale of the
// controller's stick, and what a clean (unused) record holds: these words zero, these floats 0.0 and 1.0.
constexpr uint32_t AssistFrictionTarget = 0, AssistAdhesionTarget = 4, AssistScale = 8;
constexpr uint32_t AssistCleanWords[] = {AssistFrictionTarget, AssistAdhesionTarget};
constexpr uint32_t AssistCleanZeros[] = {0x30, 0x34, 0x38};
constexpr uint32_t AssistCleanOnes[] = {AssistScale, 0x3C};

// ---- A movie's localized text (3, 12.1): the kind and the text's address in its value record, and how
// far before the record the game's handler keeps the text's id ----
constexpr uint32_t PromptValueKind = 0, PromptValueText = 8, PromptIdBefore = 8;
// Whether 12.5 knows the picture the movies put in place of Smoke screen's placeholder.
constexpr bool SmokePictureKnown = false;

// ---- The movie system's shape drawing (3, 12.7) ----
// A shape: its bounds (left, top, right, bottom in twips, floats) and the address of its path data.
constexpr uint32_t ShapeBounds = 4, ShapePath = 0x28;
// The draw call's parameters: the display context, the matrix (two rows of three floats, twips to movie
// pixels) and the colour transform (a multiplier and an addend for red, green, blue and alpha).
constexpr uint32_t ShapeDrawContext = 0, ShapeDrawMatrix = 0x0C, ShapeDrawColour = 0x24;
// The display context: the render configuration, screen pixels per movie pixel, nonzero while a mask is
// drawn. The configuration's renderer, its vtable's address and slots, the bytes left in its cache of kept
// vertices and indices, and the list of what is kept (12.7): begin and end of pairs of the owner's handle
// and the place in the cache.
constexpr uint32_t DisplayConfig = 0, DisplayPixelScale = 0x24, DisplayMask = 0x44;
constexpr uint32_t ConfigRenderer = 0x14, MovieRendererVtable = 0x01A4F718, MovieRendererCacheRoom = 0x2E8,
                   MovieRendererKept = 0x2EC;
constexpr uint32_t RendererSetMatrix = 0x24, RendererSetColour = 0x2C, RendererSetVertices = 0x40,
                   RendererSetIndices = 0x44, RendererRelease = 0x48, RendererDrawTriangles = 0x4C, RendererFillVertexColour = 0x68;
}  // namespace mag_guest
#endif  // MAG_GAME_CONTROLS_LAYOUT_V1_SCALARS

#if defined(MAG_GAME_CONTROLS_LAYOUT_TABLES) && !defined(MAG_GAME_CONTROLS_LAYOUT_V1_TABLES)
#define MAG_GAME_CONTROLS_LAYOUT_V1_TABLES
// ---- Vtable sets and element kinds (2.2, 2.4), used by the guest readers ----
// Kept in the readers' anonymous namespace, as their own tables.
namespace {
constexpr uint32_t ActorVtables[] = {0x01A48888, 0x01A6AF98};
constexpr uint32_t ControllerVtables[] = {0x01A6AC30, 0x01A6AC98};
constexpr uint32_t LogicVtable = 0x01A6AE18;

struct MouseState {
    uint8_t id;
    uint32_t vtable;
    MagMouseAimState aim;
};
constexpr MouseState MouseStates[] = {
    {1, 0x01A6DD28, MagMouseAimState::Basic}, {11, 0x01A6D1F8, MagMouseAimState::Basic},
    {18, 0x01A6DB48, MagMouseAimState::Prone}, {23, 0x01A6BDF8, MagMouseAimState::Sprint}};

enum class ElementKind { Plain, Scripted };
struct ElementType {
    uint32_t primary, secondary;
    ElementKind kind;
};
constexpr ElementType ElementTypes[] = {
    {0x01A49828, 0x01A49864, ElementKind::Plain}, {0x01A49CD8, 0x01A49D14, ElementKind::Plain},
    {0x01A4A218, 0x01A4A254, ElementKind::Plain}, {0x01A4A340, 0x01A4A380, ElementKind::Plain},
    {0x01A4A520, 0x01A4A55C, ElementKind::Plain}, {0x01A64ED8, 0x01A64F14, ElementKind::Plain},
    {0x01A64F88, 0x01A64FC4, ElementKind::Plain}, {0x01A650B0, 0x01A650EC, ElementKind::Plain},
    {0x01A4FCB8, 0x01A4FCF8, ElementKind::Scripted}, {0x01A64E28, 0x01A64E68, ElementKind::Scripted},
    {0x01A64D38, 0x01A64D78, ElementKind::Scripted}};
constexpr uint32_t ScriptedCallbackDescriptor = 0x01AE28D8, ScriptedCallbackEntry = 0x00F2AD8C;
constexpr uint32_t UiHandlerVtable = 0x01A4EAB8, UiUpdateDescriptor = 0x01AE1868, UiUpdateEntry = 0x00F15B14;
}  // namespace
#endif  // MAG_GAME_CONTROLS_LAYOUT_TABLES
