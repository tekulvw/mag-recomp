/* The game controls adapter's guest layout for the retail 2.12 engine image (ELF sha256
 * 705a6ec6...a2b3), for on-foot gameplay (docs/native-controls.md, section 2.4). Include it only
 * through mag_game_controls_layout.h. Every value was qualified on the 2.12 image itself: fixed
 * objects through statement-aligned twins of the v1.0 functions that load them, vtables by their
 * class identities, offsets by the 2.12 statements that read them. The lifted seams and their pins
 * are tools/v212_controls_hooks.py.
 *
 * Not qualified, so left native on 2.12: the UI manager's packages and elements (no UI routes; the
 * 2.12 UI keeps its packages in a list and its elements in pointer arrays) and button prompts, whose
 * seam is not installed there.
 *
 * Two parts, each included once, as in the v1.0 table. */
#ifndef MAG_GAME_CONTROLS_LAYOUT_V212_SCALARS
#define MAG_GAME_CONTROLS_LAYOUT_V212_SCALARS
// UI routes (5.4, 5.5) are not qualified for this image.
#define MAG_GAME_CONTROLS_UI_ROUTES 0
#include "mag_game_controls_mouse_aim.h"
#include <cstdint>

namespace mag_guest {
// ---- Fixed objects (2.1) ----
constexpr uint32_t ObjectManager = 0x01784290, ActorPoolPointer = 0x01680370;
constexpr uint32_t InputManager = 0x01789360;
constexpr uint32_t PauseState = 0x0171F110, ProcessingState = 0x01705F20;
// The UI handler is known by its vtable alone (no UI manager address is qualified).
constexpr uint32_t UiHandler = 0;
constexpr uint32_t ObjectManagerLocalActor = 0x44;
constexpr uint32_t ActorPoolSlots = 0x28;
constexpr uint32_t InputManagerHandlers = 0x2C, InputManagerChannels = 0x7F0;
constexpr uint32_t PauseStatePaused = 0xBD0;
constexpr uint32_t ProcessingCurrent = 0x368, ProcessingDeferred = 0x36C;
// The game's application state machine (2.4): the word holding its address, its vtable, its current
// state id, and the id of the state after the end of a round (the GAME RESULTS screen), in which the
// player's handler is still registered and enabled.
constexpr uint32_t AppStatePointer = 0x0171CA80, AppStateMachineVtable = 0x01557828;
constexpr uint32_t AppStateCurrent = 4, AppStatePostgame = 9;

// ---- Vtables, descriptors and movement states (2.2) ----
constexpr uint32_t BaseHandlerVtable = 0x0154A5B0;
// 2.12 handler vtables have one more slot before the update descriptor.
constexpr uint32_t HandlerUpdateSlot = 0xC, HandlerCallbackSlot = 0x10;
// The 2.12 state ids are assigned at run time, not qualified here: states are named by vtable.
constexpr bool StateIdsQualified = false;
constexpr uint8_t PreSpawnStateId = 0;
constexpr uint32_t PreSpawnStateVtable = 0x01562DD0;
constexpr uint8_t AwaitingSpawnStateId = 20;
constexpr uint32_t AwaitingSpawnStateVtable = 0x01562200;
constexpr uint8_t DownedStateId = 7;
constexpr uint32_t DownedStateVtable = 0x015635B0;
constexpr uint32_t BaseUpdateEntry = 0x00325268, SharedToc = 0x015FC994;
// Aim assist (2.4, 7.6). The character camera, then the far, sprint, rope and ladder ones: these derive
// from it at offset 0 and run its update (0x00495E28) on themselves, so the target and the record are at
// the same offsets. The record's offset is the one the camera update passes to the assist update (from
// 0x004960CC) and the adhesion consumer to the adhesion query (0x0056B5C8).
constexpr uint32_t AssistCameraVtables[] = {0x01559B38, 0x015596F0, 0x01559448, 0x01559530, 0x01559610};
constexpr uint32_t CameraTarget = 0x2A0, CameraAssistRecord = 0x200;
constexpr uint64_t BasicYawCaller = 0x00575684, SprintYawCaller = 0x0059CD44, SprintPitchCaller = 0x0059C6CC;
// No register holds the actor at SprintPitchDamage on 2.12: the observed scope's actor is used.
constexpr int SprintPitchDamageActor = -1;
// The UI handler may be registered at most once.
constexpr bool UiHandlerRegistered = false;
// Change seats also reads Crouch/prone's keys while seated (2.3, 7.3 step 4): the seat HUD's Change
// seats prompt is the Triangle picture, which names Crouch's key (12.5).
constexpr bool SeatChangeOnStance = true;

// ---- Mounted gun (2.3, 7.5). Keep this image's threshold lift and travel accounting. ----
constexpr uint32_t GunSeatVtable = 0x01562890;
constexpr bool SteerWeaponSeat = false, GunHasSkills = true;
constexpr uint32_t GunControllerState = 0x017A5A78, GunController = 0x017A5A94, GunControllerVtable = 0x015665B0;
constexpr uint32_t GunPointer = 0x017A5A98, GunHandler = 0x017A5A9C, GunHandlerVtable = 0x015665D8;
constexpr uint32_t GunVtable = 0x01566440, GunOwner = 0xBC, GunVehicle = 0xAA;
constexpr uint32_t GunInvertState = 0x01782F70, GunInvert = 0x01782F89, GunMotionController = 0x016208D0;
constexpr uint32_t GunCameraState = 0x01783F80, GunCameraPointer = 0x01783FDC, GunCameraVtable = 0x015584B8;
constexpr uint32_t GunCameraRight = 0x01784050, GunCameraUp = 0x01784060, GunCameraBack = 0x01784070;
constexpr uint32_t SceneCameraState = 0x01785470, SceneCameraDegrees = 0x01785734;
constexpr uint32_t SceneCameraTanHalfV = 0x01785740, SceneCameraAspect = 0x01786104;
constexpr GunAxisLayout GunYaw{
    .world = 0x340, .relative = 0x324, .low = 0x32C, .high = 0x330, .speed = 0x364, .top = 0x2B8, .ramp = 0x2B0,
    .push = 0x31C, .step = 0x334, .correction = 0x338,
    .plain_speed = 0x27C, .exponent = 0x2B4, .start_push = 0x290, .base_speed = 0x298};
constexpr GunAxisLayout GunPitch{
    .world = 0x360, .relative = 0x344, .low = 0x34C, .high = 0x350, .speed = 0x368, .top = 0x30C, .ramp = 0x304,
    .push = 0x320, .step = 0x354, .correction = 0x358,
    .plain_speed = 0x2D0, .exponent = 0x308, .start_push = 0x2E4, .base_speed = 0x2EC};

// ---- Record fields (2.2) ----
constexpr uint32_t ActorYawInput = 0x184, ActorYawRequest = 0x188, ActorPitchInput = 0x18C;
constexpr uint32_t ActorController = 0x590, ActorLogic = 0x594, ActorState = 0x670, ActorRemote = 0x6B8;
constexpr uint32_t StateId = 0x10;
constexpr uint32_t HandlerList = 4, HandlerPriority = 0x38, HandlerSlot = 0x3C, HandlerEnabled = 0x40;
constexpr uint32_t HandlerFixedMask = 0x44, HandlerMappedMask = 0x48;
constexpr uint32_t ControllerHandler = 12;
constexpr uint32_t PadConsumed = 0x80;
constexpr uint32_t RecordToken = 0, RecordBinding = 4, RecordTuning = 8, RecordTuple = 0x0C;
constexpr uint32_t TuningCurve = 4, TuningLow = 8, TuningHigh = 0x0C, TuningEpsilon = 0x10, TuningThreshold = 0x14,
                   TuningPress = 0x18, TuningGap = 0x1C, TuningRepeat = 0x20, TuningInterval = 0x24,
                   TuningRefocus = 0x28;
// Camera assist record (2.4), from the assist update's own reset. It grew by two friction scales and two
// drift rates of a PlayStation Move controller's pointer. The target timers (+0x14, +0x18) are not part
// of a clean record: the reset leaves them.
constexpr uint32_t AssistFrictionTarget = 0, AssistAdhesionTarget = 4, AssistScale = 8;
constexpr uint32_t AssistCleanWords[] = {AssistFrictionTarget, AssistAdhesionTarget};
constexpr uint32_t AssistCleanZeros[] = {0x30, 0x34, 0x38, 0x40, 0x44};
constexpr uint32_t AssistCleanOnes[] = {AssistScale, 0x0C, 0x10, 0x3C};

// ---- A movie's localized text (3, 12.1): the kind and the text's address in its value record, and how
// far before the record the game's handler keeps the text's id ----
constexpr uint32_t PromptValueKind = 4, PromptValueText = 8, PromptIdBefore = 8;
// Whether 12.5 knows the picture the movies put in place of Smoke screen's placeholder.
constexpr bool SmokePictureKnown = true;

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
constexpr uint32_t DisplayConfig = 0, DisplayPixelScale = 0x24, DisplayMask = 0x4C;
constexpr uint32_t ConfigRenderer = 0x0C, MovieRendererVtable = 0x0154B4E8, MovieRendererCacheRoom = 0x250,
                   MovieRendererKept = 0x254;
constexpr uint32_t RendererSetMatrix = 0x24, RendererSetColour = 0x2C, RendererSetVertices = 0x40,
                   RendererSetIndices = 0x44, RendererRelease = 0x48, RendererDrawTriangles = 0x4C, RendererFillVertexColour = 0x68;
}  // namespace mag_guest
#endif  // MAG_GAME_CONTROLS_LAYOUT_V212_SCALARS

#if defined(MAG_GAME_CONTROLS_LAYOUT_TABLES) && !defined(MAG_GAME_CONTROLS_LAYOUT_V212_TABLES)
#define MAG_GAME_CONTROLS_LAYOUT_V212_TABLES
namespace {
constexpr uint32_t ActorVtables[] = {0x01539278, 0x01560CB0};
constexpr uint32_t ControllerVtables[] = {0x01560948, 0x015609B0};
constexpr uint32_t LogicVtable = 0x01560B30;

struct MouseState {
    uint8_t id;
    uint32_t vtable;
    MagMouseAimState aim;
};
// The v1.0 ids, for the census only: StateIdsQualified is false, so the vtable decides.
constexpr MouseState MouseStates[] = {
    {1, 0x01563D68, MagMouseAimState::Basic}, {11, 0x015631C0, MagMouseAimState::Basic},
    {18, 0x01563B70, MagMouseAimState::Prone}, {23, 0x01561CC0, MagMouseAimState::Sprint}};
// The UI handler: its vtable and the update descriptor at its HandlerUpdateSlot.
constexpr uint32_t UiHandlerVtable = 0x0154B758, UiUpdateDescriptor = 0x015AD828, UiUpdateEntry = 0x00CDE9F4;
}  // namespace
#endif  // MAG_GAME_CONTROLS_LAYOUT_TABLES
