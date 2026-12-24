#include "mag_game_controls_shapes.h"

/* The game's button pictures drawn as filled shapes (docs/native-controls.md, section 12.7): bounds in
 * twips, and the size and SHA-256 of each one's outline data as the game keeps it. Identities that verify
 * inputs; nothing of the game's art is here. Movies hold the same picture with their own few bytes of
 * encoding, so one button has several. Two images, two tables: each lists what its own movies hold. */
namespace {
using Role = MagPromptShapeRole;
const std::vector<MagPromptShapeIdentity> game_shapes = {
#if defined(MAG_RETAIL_V212)
    // L1 and R1 tab boxes.
    {{-211, -170, 212, 171}, 61, "620bf0ae5f9903f6a35d956b4d4db0def529fda394c0c541cabccdd1fb5b2ff1", MagPadButton::L1},
    {{-10, -10, 413, 331}, 60, "1e9445613897b8774ee13ba5b9a030dd048c50ed2f86bf750ef0c5f005301926", MagPadButton::L1},
    {{-10, -10, 413, 331}, 61, "48bd48375a93640ba498f2f6280a77c129a4c5d4795e9809004c2b368c818938", MagPadButton::L1},
    {{-10, -10, 413, 331}, 57, "4d7b51494254fab58a17788f2cf8b7a894e7a60da8d2bcf86df0359f0e86e876", MagPadButton::L1},
    {{-10, -10, 413, 331}, 57, "80330c2944f603f5bfc76b7f416d990c2bce2bab4f5f4604b81c49dbe23e5bd4", MagPadButton::L1},
    {{-10, -10, 413, 331}, 61, "c22407e555ba4b8d3f3bd7c334ea1e5650748367259f1bb445fc171fd4feeced", MagPadButton::L1},
    {{-10, -10, 413, 331}, 60, "f2824804cba57c40461183814685fe9fe5c82e023f3fcef06cf6754963f85dcb", MagPadButton::L1},
    {{-211, -170, 212, 171}, 113, "20c06a242c61dec2ca75c9df24eb732002911ba62842064f8258e373924dcf2d", MagPadButton::R1},
    {{-10, -10, 413, 331}, 113, "925bb8b62b216e496a4866e962752a3efc3247c718f42ada5ec4eef96f7a2d74", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "9266ad2ed72406713bd6640512af08c317155bd103cf43335e8a09ef02b4e185", MagPadButton::R1},
    {{-10, -10, 413, 331}, 109, "b9713da781a99b2c7fae331861f788b67d04b78c978bc5ed82a02d7701f0e394", MagPadButton::R1},
    {{-10, -10, 413, 331}, 113, "bb0add45cf07672e302f3562fb3d137199facb1ea5dc46b5b81199a50d712ea4", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "bc95b04db7839f5ea87244fe102e815702253d5f49e67a0b3212c7cbad1a8fb9", MagPadButton::R1},
    {{-10, -10, 413, 331}, 111, "d5703030ac17fd8d95ea23511d210489a8bf22ea2a5b8b07d1bd7c9253bc1a98", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "d5a271a2daef9a9a3f05d68ba33d923efe63d475cb3881f96179262198bc8c68", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "d61260964e40346b495e0603e29783b2a1f3a7f27ad001201e430cd3a95c8417", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "e6704abb96ae64fb73c531bb1430121ff7f567c754e83665bcf3aa273205e3cc", MagPadButton::R1},
    // L2 and R2 boxes in one piece.
    {{-11, -10, 405, 416}, 96, "6a28d9bb72ee1119a27c0db3c5364970f02142dcb07de9cd4b0827647f016b05", MagPadButton::L2},
    {{-11, -10, 405, 416}, 96, "d25f82c84adac1159e67fd1ce06b41bc6586d24bd4e5be5eb73145c4b2ba34f3", MagPadButton::L2},
    {{-11, -10, 405, 416}, 150, "43be1171e587555620b8bc8bcc5cb9790d14a70792042f0541c7bd165c29442a", MagPadButton::R2},
    // The queue panel's R3.
    {{-202, 161, 302, 656}, 243, "1b31afdf687ff09fafa2acaba057c15860fa5f5f267dba9f0d578169deea48f9", MagPadButton::R3},
    // The Start arrow.
    {{0, 0, 411, 290}, 38, "a8ba9281217cff354afa15c6beea39c8af12f5a4a24b081d60180314aa5b8663", MagPadButton::Start},
    // Square and Triangle.
    {{0, 0, 421, 421}, 105, "39d8c1b90edc1e040d2d5e2c670f747b99acbaa0142fff654adefab8c9171fc4", MagPadButton::Square},
    {{0, 0, 421, 421}, 105, "44ce0211332eae673df50b5d7824cb2f5d47b35f733f4cee7159f0501f4ac6cd", MagPadButton::Square},
    {{0, 0, 421, 421}, 105, "4eb1ec681b738321f35c0ef2fa48ffab3e5c2828469355554fcec14f105facf4", MagPadButton::Square},
    {{0, 0, 421, 421}, 110, "20d7fe0b95ee584f09e65928541ea9e12e28bc85ef0cd9427f9c75fe7742d273", MagPadButton::Triangle},
    // A gunner's R1 (Fire) and R2 (the secondary weapon, which Aim's keys fire).
    {{-10, -10, 413, 331}, 109, "e7df2b0717e62f208cdc44cbcc2b31f25f7bde9d16f7711fbde384dfef49e7c7", MagPadButton::R1, Role::Key, {}, "Fire"},
    {{-10, -10, 413, 331}, 142, "117cac856c32a32053e0967f8a3b4a5827c88028c28fe09ddeec63fcf119099d", MagPadButton::R2, Role::Key, {}, "AimHold"},
    // The spawn bar's D-pad, and its left and right alone.
    {{0, 0, 1239, 1356}, 202, "993ebdab1cb95ec661fe680c1b1ae916b3dfffd23765b058c7aa4d3798f5dede", MagPadButton::Up, Role::Pad},
    {{1328, 260, 2532, 663}, 139, "a3059b980b924235760e2a72e8c27db01bb9282a6fc4ed7121818e303c2a72e2", MagPadButton::Left, Role::PadPair},
    // The empty button under the movie's own "X" (nobody can revive you: bleed out).
    {{0, 0, 421, 421}, 87, "9f2bbb20721f8bbc95f901e4b8811c14bec5b94aa4a1082f7fc0923d47eeada9", MagPadButton::Cross, Role::Blank, {}, "Bleedout", "X"},
    // Lettering over an empty box.
    {{77, 113, 284, 274}, 39, "c9c58cccb97f927ba45cf445b4d90de94503e5c2483c4e641902211dd949bb98", MagPadButton::L1, Role::Cover, {-10, 29, 413, 370}},
    {{-122, -125, 119, 19}, 131, "72db3f78ac729ebc62e69c626cbc937cbc953938b5a41ec0e56cd1e94ae397ce", MagPadButton::R2, Role::Cover, {-208, -214, 208, 212}},
    {{76, 79, 317, 223}, 132, "28bd928cfe1d8a6e7e7c7b7daa9921c2110a8a8d104ba37ce105b196f75026fe", MagPadButton::R2, Role::Cover, {-10, -10, 406, 416}},
    {{76, 79, 317, 223}, 132, "5daf7562b17e683bf4b47d4ce31c05d2405b5c2c3f51d141a1687b0453bf4a91", MagPadButton::R2, Role::Cover, {-10, -10, 406, 416}},
    {{76, 79, 317, 223}, 132, "91a41811ff34f8e0363a0ace3f632fe8d837628d1ab06295d3f546bcb23731ed", MagPadButton::R2, Role::Cover, {-10, -10, 406, 416}},
    {{76, 79, 317, 223}, 132, "9eefbc89097828f1c1b5eb81da3a12969bf663e4c5899719345fb8146918e453", MagPadButton::R2, Role::Cover, {-10, -10, 406, 416}},
    {{76, 79, 317, 223}, 132, "d46bf1ce71f2d1442de446ab6e4f0d828fe3b9c6e4100cc5f6abfb793ddd24b5", MagPadButton::R2, Role::Cover, {-10, -10, 406, 416}},
    {{76, 79, 317, 223}, 132, "f678d7107d79805957d1d8901acea23316a69224ebf7e969b16d3c2df0cdfbf4", MagPadButton::R2, Role::Cover, {-10, -10, 406, 416}},
    {{-105, -124, 117, 21}, 75, "325e23ddf0af0eb51db4c38e17c06da3f9ee75cf06a2f5e620a054ed179807df", MagPadButton::L2, Role::Cover, {-208, -214, 208, 212}},
    {{93, 79, 315, 224}, 79, "86dd981b95499cfe05515c0bba29b3bdfa70a4590c6020e40580c6d41b7afe73", MagPadButton::L2, Role::Cover, {-10, -10, 406, 416}},
    // The pause menu's R3 and L3, over the stick beside them.
    {{0, 0, 363, 228}, 174, "5a0f1e4796208cd5fa561f3f6bed1c60ac3f3c6d61761113f6637b0837070007", MagPadButton::R3, Role::Cover, {460, -132, 975, 366}},
    {{0, 0, 363, 228}, 116, "43895d064bf1495a2cf36a62880c434ea8d30a6679cd03c2719efd6cf6628694", MagPadButton::L3, Role::Cover, {460, -132, 975, 366}},
#else
    // L1 and R1 tab boxes.
    {{-211, -170, 212, 171}, 61, "620bf0ae5f9903f6a35d956b4d4db0def529fda394c0c541cabccdd1fb5b2ff1", MagPadButton::L1},
    {{-10, -10, 413, 331}, 60, "1e9445613897b8774ee13ba5b9a030dd048c50ed2f86bf750ef0c5f005301926", MagPadButton::L1},
    {{-10, -10, 413, 331}, 61, "48bd48375a93640ba498f2f6280a77c129a4c5d4795e9809004c2b368c818938", MagPadButton::L1},
    {{-10, -10, 413, 331}, 57, "4d7b51494254fab58a17788f2cf8b7a894e7a60da8d2bcf86df0359f0e86e876", MagPadButton::L1},
    {{-10, -10, 413, 331}, 58, "66d4dd5da25230399e2b7fc4424e7f39051974d20a856cf674679a8bf191dbe5", MagPadButton::L1},
    {{-10, -10, 413, 331}, 57, "a8dd5b95aca2fcd8fe40e4cb043b3a5c54bfa9dc8dc89a1077719314b250bc4f", MagPadButton::L1},
    {{-10, -10, 413, 331}, 60, "f2824804cba57c40461183814685fe9fe5c82e023f3fcef06cf6754963f85dcb", MagPadButton::L1},
    {{-211, -170, 212, 171}, 113, "a39f5cdf0a09efa987c42e868cbbccbc0aacedc32b79c8d97cf6a54b6f1a2927", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "0124a1fa53e1a98ab780fd7f2dd811595e2d8d48cb2b66b1e13f2066b194974e", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "8a282ad6a856430c1e8eb2c4b5672a3c3fa43e32c80903714b4786a2d42dbff1", MagPadButton::R1},
    {{-10, -10, 413, 331}, 111, "8a569670c41d23717d9f822daad9aa78adfadf7740bb8464bfa82632b7530f60", MagPadButton::R1},
    {{-10, -10, 413, 331}, 113, "925bb8b62b216e496a4866e962752a3efc3247c718f42ada5ec4eef96f7a2d74", MagPadButton::R1},
    {{-10, -10, 413, 331}, 113, "bb0add45cf07672e302f3562fb3d137199facb1ea5dc46b5b81199a50d712ea4", MagPadButton::R1},
    {{-10, -10, 413, 331}, 111, "d5703030ac17fd8d95ea23511d210489a8bf22ea2a5b8b07d1bd7c9253bc1a98", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "d5a271a2daef9a9a3f05d68ba33d923efe63d475cb3881f96179262198bc8c68", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "d61260964e40346b495e0603e29783b2a1f3a7f27ad001201e430cd3a95c8417", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "d9daa00b097fc37926d7886b479ec2d4152275418174c154cd722b1169279996", MagPadButton::R1},
    {{-10, -10, 413, 331}, 109, "dd40131cffa7f1dc367882c264a321645dfcd4569a7250a4efd9268f10979452", MagPadButton::R1},
    {{-10, -10, 413, 331}, 114, "e6704abb96ae64fb73c531bb1430121ff7f567c754e83665bcf3aa273205e3cc", MagPadButton::R1},
    // L2 and R2 boxes in one piece.
    {{-11, -10, 405, 416}, 98, "97df96877e96aa48a1d8f5ebc9382c79d5d60b6608d54954205da688cceb02ca", MagPadButton::L2},
    {{-11, -10, 405, 416}, 96, "d25f82c84adac1159e67fd1ce06b41bc6586d24bd4e5be5eb73145c4b2ba34f3", MagPadButton::L2},
    {{-10, -10, 406, 416}, 99, "7044e2412b7417f2743a8f00d23815c9aa636fa6f25166c89062605ddec4fe1d", MagPadButton::L2},
    {{-10, -10, 406, 416}, 99, "c419c1025ee47d7110032e0fcaa023d414e09e9ca74c617794470a2903b32419", MagPadButton::L2},
    {{-11, -10, 405, 416}, 150, "43be1171e587555620b8bc8bcc5cb9790d14a70792042f0541c7bd165c29442a", MagPadButton::R2},
    {{-10, -10, 407, 416}, 150, "e1c2555fb3022fe57f1987992ef18fe410d075ac1eb3d185691019774d738223", MagPadButton::R2},
    // The Start arrow.
    {{0, 0, 411, 290}, 38, "a8ba9281217cff354afa15c6beea39c8af12f5a4a24b081d60180314aa5b8663", MagPadButton::Start},
    {{0, 0, 411, 290}, 39, "fd857e0bf09aa3a436aba7404c3e1e63093e7802a217fb5883a1187b01feb87a", MagPadButton::Start},
    // Square and Triangle.
    {{0, 0, 421, 421}, 105, "39d8c1b90edc1e040d2d5e2c670f747b99acbaa0142fff654adefab8c9171fc4", MagPadButton::Square},
    {{0, 0, 421, 421}, 105, "44ce0211332eae673df50b5d7824cb2f5d47b35f733f4cee7159f0501f4ac6cd", MagPadButton::Square},
    {{0, 0, 421, 421}, 105, "4eb1ec681b738321f35c0ef2fa48ffab3e5c2828469355554fcec14f105facf4", MagPadButton::Square},
    {{0, 0, 421, 421}, 110, "20d7fe0b95ee584f09e65928541ea9e12e28bc85ef0cd9427f9c75fe7742d273", MagPadButton::Triangle},
    // A gunner's R1 (Fire) and R2 (the secondary weapon, which Aim's keys fire).
    {{-10, -10, 413, 331}, 109, "e7df2b0717e62f208cdc44cbcc2b31f25f7bde9d16f7711fbde384dfef49e7c7", MagPadButton::R1, Role::Key, {}, "Fire"},
    {{-10, -10, 413, 331}, 148, "89f748743da1602867b164120df0c12217a7f8c827338af4fb239855308871a6", MagPadButton::R2, Role::Key, {}, "AimHold"},
    // The spawn bar's D-pad, and its left and right alone.
    {{0, 0, 1239, 1356}, 202, "993ebdab1cb95ec661fe680c1b1ae916b3dfffd23765b058c7aa4d3798f5dede", MagPadButton::Up, Role::Pad},
    {{1328, 260, 2532, 663}, 139, "a3059b980b924235760e2a72e8c27db01bb9282a6fc4ed7121818e303c2a72e2", MagPadButton::Left, Role::PadPair},
    // The empty button under the movie's own "X" (nobody can revive you: bleed out).
    {{0, 0, 421, 421}, 87, "9f2bbb20721f8bbc95f901e4b8811c14bec5b94aa4a1082f7fc0923d47eeada9", MagPadButton::Cross, Role::Blank, {}, "Bleedout", "X"},
    // Lettering over an empty box.
    {{77, 113, 284, 274}, 39, "c9c58cccb97f927ba45cf445b4d90de94503e5c2483c4e641902211dd949bb98", MagPadButton::L1, Role::Cover, {-10, 29, 413, 370}},
    // The pause menu's stick, and the "R3" beside it.
    {{0, 0, 669, 647}, 240, "f7db936b3ba220041e706a4c696014dd682907bcffb970af68bbc43eff08e4bb", MagPadButton::R3},
    {{1602, 208, 1965, 436}, 176, "de972674392be3316d7847f78ed942fde2c111331acd8f4badba526b3c739ef6", MagPadButton::R3, Role::Beside},
#endif
};
}  // namespace

const std::vector<MagPromptShapeIdentity>& mag_game_prompts_shape_identities() { return game_shapes; }
