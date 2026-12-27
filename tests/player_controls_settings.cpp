#include "player_controls_settings.h"
#include "player_controls_store.h"
#include <cassert>
#include <fstream>
using namespace mag;
int main(int argc,char**argv) {
    assert(argc==2); ControlsSettingsRegistration reg;
    reg.path=std::filesystem::path(argv[1])/"controls.json";
    reg.actions={{1,"Move",1,3},{2,"Fire",1,7}};
    reg.defaults.bindings={{{InputSource::Keyboard,26},1},{{InputSource::Mouse,0},2},{{InputSource::Controller,10},2}};
    bool marker=false;
    unsigned applied=0;reg.apply=[&](const ControlsProfile& p){assert(p.mouse.radians_per_count==.002);marker=p.mouse.gun_aim_marker;++applied;};
    reg.validate=[](const ControlsProfile& p){if(p.mouse.radians_per_count>1)throw std::invalid_argument("unsupported");};
    static bool backend=true;
    reg.gun_marker_available=[] {return backend;};
    mag_controls_settings_register(reg); assert(mag_controls_settings_available());
    assert(mag_controls_gun_marker_available());
    backend=false;assert(!mag_controls_gun_marker_available());
    backend=true;
    bool has_key=true;
    auto draft=mag_controls_settings_load(&has_key); assert(draft.bindings.size()==3 && !has_key);
    assert(mag_controls_settings_edit(draft,{{InputSource::Keyboard,26},2},0)==1);
    assert(draft.bindings[0].action==1);
    assert(mag_controls_settings_edit(draft,{{InputSource::Keyboard,26},2},0,false,true)==0);
    assert(draft.bindings.size()==2);
    mag_controls_settings_reset(draft,false);assert(draft.bindings.size()==3);
    assert(mag_controls_settings_edit(draft,{{InputSource::Controller,0},2},0,true)==0 && draft.controller_remap);
    assert(draft.bindings.size()==2);
    bool rejected=false;try{mag_controls_settings_edit(draft,{{InputSource::Controller,0},1},0);}catch(...){rejected=true;}assert(rejected);
    assert(!draft.mouse.gun_aim_marker);
    draft.mouse.gun_aim_marker=true;
    draft.mouse.radians_per_count=.002;mag_controls_settings_save(draft);assert(applied==1 && marker);
    auto reset=mag_controls_settings_load(&has_key);assert(reset.mouse.gun_aim_marker && has_key);
    mag_controls_settings_reset(reset,true);assert(reset.mouse.gun_aim_marker);
    mag_controls_settings_reset(reset,false);assert(!reset.mouse.gun_aim_marker);
    assert(mag_controls_settings_load().bindings.size()==2); // Explicit unbound must survive reload.
    auto invalid=draft;invalid.mouse.radians_per_count=2;invalid.mouse.gun_aim_marker=false;
    rejected=false;try{mag_controls_settings_save(invalid);}catch(...){rejected=true;}assert(rejected&&applied==1);
    assert(marker && mag_controls_settings_load().mouse.gun_aim_marker);
    assert(mag_controls_settings_load().mouse.radians_per_count==.002);
    for(uint32_t code:{4u,6u,11u,12u,13u,14u}) {
        auto buttons=mag_controls_settings_load();
        assert(mag_controls_settings_edit(buttons,{{InputSource::Controller,code},2},0)==0);
        assert(buttons.controller_remap);
        assert(std::any_of(buttons.bindings.begin(),buttons.bindings.end(),[&](auto b){return b.action==2&&b.control==PhysicalControl{InputSource::Controller,code};}));
    }
    assert(mag_controls_settings_control_name({InputSource::Controller,4})=="Select / Back");
    assert(mag_controls_settings_control_name({InputSource::Controller,6})=="Start / Menu");
    assert(mag_controls_settings_control_name({InputSource::Mouse,MouseWheelUp})=="Wheel up");
    assert(mag_controls_settings_control_name({InputSource::Mouse,MouseWheelDown})=="Wheel down");
    mag_controls_settings_unregister();assert(!mag_controls_settings_available());
    reg.actions.push_back({3,"Start",17,7,"Native menu / command buttons"});
    reg.defaults.catalog_revision=1;
    reg.defaults.bindings.push_back({{InputSource::Keyboard,41},3,17});
    reg.defaults.bindings.push_back({{InputSource::Controller,6},3,17});
    reg.upgrade=[](ControlsProfile& p){if(p.catalog_revision==0){p.bindings.push_back({{InputSource::Keyboard,41},3,17});p.bindings.push_back({{InputSource::Controller,6},3,17});p.catalog_revision=1;}};
    mag_controls_settings_register(reg);auto migrated=mag_controls_settings_load();
    assert(migrated.catalog_revision==1 && migrated.mouse.gun_aim_marker);
    assert(mag_controls_settings_edit(migrated,{{InputSource::Keyboard,0},3,17},0,true)==0);
    assert(mag_controls_settings_edit(migrated,{{InputSource::Controller,0},3,17},0,true)==0);
    mag_controls_settings_save(migrated);auto unbound=mag_controls_settings_load();
    assert(unbound.catalog_revision==1 && std::none_of(unbound.bindings.begin(),unbound.bindings.end(),[](auto b){return b.action==3;}));
    mag_controls_settings_unregister();
    // A profile saved by an older catalog binds an action (9) the catalog has since retired: it
    // loads only while registered as retired, and the upgrade removes it.
    auto old_profile=unbound;old_profile.bindings.push_back({{InputSource::Keyboard,16},9});
    const ActionId old_catalog[]={1,2,3,9};
    assert(mag_controls_save_profile(reg.path,old_profile,old_catalog));
    mag_controls_settings_register(reg);
    rejected=false;try{(void)mag_controls_settings_load();}catch(...){rejected=true;}assert(rejected);
    mag_controls_settings_unregister();
    reg.retired={9};
    reg.upgrade=[](ControlsProfile& p){if(p.catalog_revision==1){std::erase_if(p.bindings,[](auto b){return b.action==9;});p.catalog_revision=2;}};
    reg.defaults.catalog_revision=2;
    mag_controls_settings_register(reg);auto retired=mag_controls_settings_load();
    assert(retired.catalog_revision==2 && std::none_of(retired.bindings.begin(),retired.bindings.end(),[](auto b){return b.action==9;}));
    assert(retired.mouse.gun_aim_marker);
    retired.mouse.gun_aim_marker=false;
    mag_controls_settings_save(retired);
    assert(!marker && !mag_controls_settings_load(&has_key).mouse.gun_aim_marker && !has_key);
    mag_controls_settings_unregister();
}
