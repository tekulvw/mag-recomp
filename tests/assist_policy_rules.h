// The aim-assist rule of Automatic mode (docs/native-controls.md, 7.6) as one synthetic script, run
// against both policy implementations: src/player_controls.cpp and the Rust engine behind
// src/player_controls_rust.cpp.
#pragma once
#include "player_controls.h"
#include <stdexcept>
struct AssistPolicyRules {
    mag::InputPolicy p;
    mag::PolicyEvents idle;  // controller connected, stick neutral, nothing else
    AssistPolicyRules() { idle.controller_connected=true; }
    void step(const mag::PolicyEvents& e,bool allowed,const char* why) {
        p=mag::mag_controls_update_policy(p,e);
        if(mag::mag_controls_assist_allowed(p)!=allowed)throw std::runtime_error(why);
    }
    mag::PolicyEvents push() const {auto e=idle;e.stick_neutral=false;e.fresh_stick_deflection=true;return e;}
    mag::PolicyEvents hold() const {auto e=idle;e.stick_neutral=false;return e;}
    void run() {
        using namespace mag;
        step(idle,true,"a controller session starts without assist");
        auto key=idle;key.gameplay_kbm=true;key.kbm_held=true;key.kbm_settled=false;
        step(key,false,"a gameplay key left assist on");
        if(!p.kbm_used_this_process || !p.kbm_in_use)throw std::runtime_error("history and device in use were not both recorded");
        // The stick takes over: at once when keyboard and mouse are quiet.
        step(push(),true,"a fresh stick did not restore assist");
        if(!p.kbm_used_this_process || p.kbm_in_use || p.look_owner!=LookOwner::Controller)throw std::runtime_error("the takeover changed history or left look");
        step(hold(),true,"a held stick lost assist");
        step(idle,true,"a centred stick lost assist");
        // Mouse motion revokes at once, even with the stick still pushed or pushed in the same poll.
        auto mouse=push();mouse.mouse_motion=mouse.mouse_captured=true;
        step(mouse,false,"mouse motion with a pushed stick kept assist");
        step(hold(),false,"a stick held since the mouse moved restored assist");
        // A stick inside its neutral zone never counts, however long.
        for(int i=0;i<100;++i)step(idle,false,"a neutral stick restored assist");
        // A key held with the stick pushed stays denied, and its release alone gives nothing back.
        auto held=push();held.kbm_held=true;held.kbm_settled=false;
        step(held,false,"a held key and a pushed stick had assist");
        auto settled=hold();
        step(settled,false,"releasing the key alone restored assist");
        step(idle,false,"centring the stick restored assist");
        // During the settle time a fresh push waits; it counts once the time passed, if still pushed.
        auto early=push();early.kbm_settled=false;
        step(early,false,"assist came back inside the settle time");
        auto waiting=hold();waiting.kbm_settled=false;
        step(waiting,false,"assist came back while waiting");
        step(hold(),true,"a stick pushed through the settle time did not restore assist");
        step(key,false,"a key press did not revoke assist again");
        step(early,false,"an early push restored assist");
        step(idle,false,"a flick inside the settle time restored assist");
        step(hold(),false,"a stick that was never fresh restored assist");
        step(idle,false,"idle restored assist");
        // Menus and lost focus neither grant nor keep a waiting push.
        step(early,false,"early push");
        auto menu=hold();menu.gameplay=false;
        step(menu,false,"a menu granted assist");
        step(hold(),false,"a push from before a menu restored assist");
        step(idle,false,"idle");
        auto unfocused=push();unfocused.focused=false;
        step(unfocused,false,"an unfocused window granted assist");
        step(hold(),false,"a stick held through a focus change restored assist");
        step(idle,false,"idle");
        // A disconnect grants nothing, and neither does a push without a controller.
        step(early,false,"early push");
        auto gone=hold();gone.controller_connected=false;
        step(gone,false,"a disconnect granted assist");
        step(hold(),false,"a push from before a disconnect restored assist");
        step(idle,false,"idle");
        auto absent=push();absent.controller_connected=false;
        step(absent,false,"a push without a controller granted assist");
        step(idle,false,"idle");
        step(push(),true,"the stick did not restore assist after the refusals");
        step(gone,true,"a disconnect changed the device in use");
        // Modes: Keyboard & Mouse never allows assist, Controller always does, and Automatic keeps the
        // device in use across them.
        auto mode=push();mode.requested_mode=InputMode::KBM;
        step(mode,false,"Keyboard & Mouse mode allowed assist");
        step(idle,false,"Keyboard & Mouse mode allowed assist");
        step(push(),false,"the stick restored assist in Keyboard & Mouse mode");
        mode=idle;mode.requested_mode=InputMode::Controller;
        step(mode,true,"Controller mode denied assist");
        step(key,true,"a key denied assist in Controller mode");
        mode.requested_mode=InputMode::Auto;
        step(mode,false,"Automatic forgot that the keyboard and mouse were in use");
        step(push(),true,"the stick did not restore assist after Controller mode");
        mode=idle;mode.requested_mode=InputMode::Controller;
        step(mode,true,"Controller mode denied assist");
        mode.requested_mode=InputMode::Auto;
        step(mode,true,"Automatic lost the controller in use");
    }
};
