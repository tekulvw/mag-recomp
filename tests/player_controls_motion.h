#pragma once
#include "player_controls.h"
#include <atomic>
#include <stdexcept>
#include <thread>

// Run identically against the C++ engine and the Rust facade.
inline void motion_total_tests() {
    using namespace mag;
    auto check=[](bool ok,const char* what){ if(!ok) throw std::runtime_error(what); };
    auto live=[](){return mag_controls_try_mouse_total().value();};
    auto at=[](MouseMotionTotal t,double x,double y){
        return t.total_dx==x && t.total_dy==y && t.capture_generation==mag_controls_current_generation();
    };
    mag_controls_configure({});
    mag_controls_set_window_capture(true,true);
    uint64_t sequence=0;
    auto key=[&](){return InputFrameKey{1,++sequence,0};};
    double x=0,y=0;
    for(int split=0;split<=16;++split){
        const auto k=key();
        mag_controls_push_relative_mouse(split*.25,-split*.5);
        x+=split*.25;y-=split*.5;
        const auto& sealed=mag_controls_seal_sample(k);
        check(at(sealed.mouse_total,x,y) && at(live(),x,y),"sealing lost or repeated motion");
        mag_controls_push_relative_mouse((16-split)*.25,-(16-split)*.5);
        check(at(mag_controls_seal_sample(k).mouse_total,x,y),"duplicate seal sampled again");
        const auto& frame=mag_controls_attach_sample(k,InputContext::OnFoot);
        check(frame.mouse_captured && at(frame.mouse_total,x,y),"attachment resampled pending motion");
        x+=(16-split)*.25;y-=(16-split)*.5;
        mag_controls_retire_frame(k);
        check(at(live(),x,y) && at(live(),x,y),"live reads consumed motion");
    }
    for(int loss=0;loss<3;++loss){
        auto before=live();
        if(loss==0)mag_controls_set_window_capture(false,true);
        if(loss==1)mag_controls_set_window_capture(true,false);
        if(loss==2)mag_controls_set_supported_context(false);
        mag_controls_push_mouse(100,100);
        check(!mag_controls_try_mouse_total(),"inactive capture visible");
        mag_controls_set_window_capture(true,true);
        mag_controls_set_supported_context(true);
        check(before.capture_generation!=live().capture_generation && at(live(),0,0),"old capture leaked");
        mag_controls_push_mouse(-2,3);
        check(at(live(),-2,3),"lost reacquired motion");
    }
    auto k=key();
    const auto& old=mag_controls_seal_sample(k);
    mag_controls_set_window_capture(true,false);
    mag_controls_set_window_capture(true,true);
    mag_controls_push_mouse(3,-1);
    const auto& revoked=mag_controls_attach_sample(k,InputContext::OnFoot);
    check(old.mouse_total.capture_generation!=live().capture_generation && !revoked.mouse_captured &&
          at(revoked.mouse_total,0,0) && at(live(),3,-1),"revoked poll exposed new motion");
    mag_controls_retire_frame(k);
    k=key();
    check(at(mag_controls_seal_sample(k).mouse_total,3,-1),"fresh counts missing from poll");
    mag_controls_push_mouse(7,8);
    const auto& changed=mag_controls_attach_sample(k,InputContext::Menu);
    check(at(changed.mouse_total,0,0) && at(live(),0,0),"context change replayed counts");
    mag_controls_retire_frame(k);
    k=key();
    mag_controls_acquire_frame(k,InputContext::OnFoot);
    mag_controls_retire_frame(k);
    mag_controls_push_mouse(7,8);
    mag_controls_seal_sample(key()); // rejected without attachment
    k=key();
    check(at(mag_controls_seal_sample(k).mouse_total,0,0),"skipped poll survived");
    mag_controls_attach_sample(k,InputContext::OnFoot);
    mag_controls_retire_frame(k);

    // An event racing a seal belongs to exactly one side of its cut. Compare
    // the cumulative poll displacements with each sealed pair and both live axes.
    std::atomic<bool> done=false;
    constexpr int count=20000;
    std::thread producer([&]{
        for(int i=0;i<count;++i)mag_controls_push_relative_mouse(.5,-.25);
        done=true;
    });
    bool consistent=true;
    x=y=0;
    auto poll=[&]{
        auto id=key();
        const auto& sample=mag_controls_seal_sample(id);
        const auto& frame=mag_controls_attach_sample(id,InputContext::OnFoot);
        x+=frame.mouse_dx;y+=frame.mouse_dy;
        consistent &= at(sample.mouse_total,x,y) && at(frame.mouse_total,x,y);
        if(auto now=mag_controls_try_mouse_total())
            consistent &= now->total_dx>=x && now->total_dx==-2*now->total_dy;
        mag_controls_retire_frame(id);
    };
    do {poll();} while(!done);
    producer.join();
    poll();
    check(consistent && x==count*.5 && y==-count*.25 && at(live(),x,y),"motion raced sealing");
}
