#include "player_controls_store.h"
#include "player_preferences_file.h"
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <stdexcept>
using namespace mag;
static void check(bool ok,const char* why) { if(!ok) throw std::runtime_error(why); }
static std::string read(const std::filesystem::path& path) { std::ifstream f(path); return {std::istreambuf_iterator<char>(f),{}}; }
static void write(const std::filesystem::path& path,const std::string& text) { std::ofstream f(path); f<<text; }
int main(int argc,char** argv) {
 try {
    if(argc!=2) return 2;
    const std::filesystem::path root=argv[1], path=root/"controls.json", old=root/"settings.json";
    const ActionId catalog[]={1,2};
    const std::string original=R"({"schema_version":1,"server_address":"example.test","render_scale":200})";
    write_player_preferences_file(old,original);
    bool has_key=true;
    const auto defaults=mag_controls_load_profile(path,catalog,&has_key);
    check(defaults.mode==InputMode::Auto && defaults.bindings.empty(),"missing controls return defaults without changing old settings");
    check(!defaults.mouse.gun_aim_marker && !has_key,"missing controls default to Direct");
    ControlsProfile profile; profile.controller_remap=true;profile.catalog_revision=7; profile.mode=InputMode::KBM; profile.mouse.ads_gain=.4; profile.mouse.scoped_gain=.2;
    profile.mouse.invert_y=true; profile.controller.response=ControllerResponse::Linear; profile.controller.inner_x=.15; profile.controller.outer_x=.1;
    profile.bindings={{{InputSource::Keyboard,26},1,1,BindingBehavior::Toggle},{{InputSource::Controller,0},2,1}};
    check(mag_controls_save_profile(path,profile,catalog),"profile save succeeds");
    const auto loaded=mag_controls_load_profile(path,catalog); const auto good=read(path);
    check(loaded.catalog_revision==7 && loaded.controller_remap && loaded.mode==profile.mode && loaded.mouse.ads_gain==.4 && loaded.mouse.invert_y && loaded.controller.inner_x==.15 &&
          loaded.bindings.size()==2 && loaded.bindings[0].behavior==BindingBehavior::Toggle && loaded.bindings[1].control.source==InputSource::Controller,"independent controller and KBM preferences round trip");
    check(read(old)==original,"controls save preserves existing settings bytes");
    check(!loaded.mouse.gun_aim_marker && good.find("gun_aim_marker")==std::string::npos,"Direct must omit gun_aim_marker");
    auto marker=loaded;
    marker.mouse.gun_aim_marker=true;
    check(mag_controls_save_profile(path,marker,catalog),"Marker saves");
    auto marked=read(path);
    const std::string key="\"gun_aim_marker\":true,";
    const auto pos=marked.find(key);
    const auto mouse=marked.find("\"mouse\":{");
    check(mouse<pos && pos<marked.find('}',mouse),"Marker is a boolean in mouse");
    check(marked.erase(pos,key.size())==good,"Marker adds only its own field");
    auto reloaded=mag_controls_load_profile(path,catalog,&has_key);
    check(reloaded.mouse.gun_aim_marker && has_key,"Marker survives reload");
    reloaded.mouse.gun_aim_marker=false;
    check(mag_controls_save_profile(path,reloaded,catalog) && read(path)==good,"Direct restores the original profile bytes");
    write(path,std::string(good).insert(pos,"\"gun_aim_marker\":false,"));
    has_key=false;
    const auto direct=mag_controls_load_profile(path,catalog,&has_key);
    check(!direct.mouse.gun_aim_marker && has_key && mag_controls_save_profile(path,direct,catalog) && read(path)==good,
          "Explicit false reads as Direct and saves without the key");
    (void)mag_controls_load_profile(path,catalog,&has_key);
    check(!has_key,"Saving Direct removes the downgrade risk");
    auto schema2=good;auto revAt=schema2.find("\"catalog_revision\":7,");schema2.erase(revAt,std::string("\"catalog_revision\":7,").size());
    schema2.replace(schema2.find("\"schema_version\":3"),18,"\"schema_version\":2");write(path,schema2);
    auto old2=mag_controls_load_profile(path,catalog);check(old2.catalog_revision==0 && old2.controller_remap,"schema2 revision remains unspecified");
    check(!old2.mouse.gun_aim_marker,"schema2 without the setting uses Direct");
    auto legacy=schema2;auto schemaAt=legacy.find("\"schema_version\":2");legacy.replace(schemaAt,18,"\"schema_version\":1");
    const auto schema1WithRemap=legacy;
    auto remapAt=legacy.find("\"controller_remap\":true,");check(remapAt!=std::string::npos,"schema2 field present");legacy.erase(remapAt,24);
    write(path,legacy);const auto old1=mag_controls_load_profile(path,catalog);
    check(!old1.controller_remap && !old1.mouse.gun_aim_marker,"schema1 keeps native controller ownership and Direct");write(path,good);
    auto invalid=profile; invalid.bindings[0].action=99;
    check(!mag_controls_save_profile(path,invalid,catalog) && read(path)==good,"unknown action rejects before replacing previous profile");
    invalid=profile; invalid.mouse.radians_per_count=std::numeric_limits<double>::quiet_NaN();
    check(!mag_controls_save_profile(path,invalid,catalog) && read(path)==good,"invalid sensitivity preserves previous profile");
    invalid=profile; invalid.mouse.scoped_gain=1e300;
    check(!mag_controls_save_profile(path,invalid,catalog) && read(path)==good,"unrepresentable scoped mouse gain rejected before runtime");
    invalid=profile; invalid.controller.ads_gain=1e300;
    check(!mag_controls_save_profile(path,invalid,catalog) && read(path)==good,"unrepresentable controller ADS rate rejected before runtime");
    invalid=profile; invalid.controller.inner_x=.9; invalid.controller.outer_x=.2;
    check(!mag_controls_save_profile(path,invalid,catalog) && read(path)==good,"invalid deadzones preserve previous profile");
    for(const std::string& bad:std::vector<std::string>{"{broken", "{}", good+"garbage"}) {
        write(path,bad); bool rejected=false;
        try { (void)mag_controls_load_profile(path,catalog); } catch(const std::exception&) { rejected=true; }
        check(rejected && read(path)==bad,"corrupt controls remain untouched for explicit recovery");
    }
    const auto changed=[&](const std::string& before,const std::string& after) {
        auto data=good; const auto found=data.find(before); check(found!=std::string::npos,"test payload key exists");
        data.replace(found,before.size(),after); return data;
    };
    // New fields can precede or follow known ones. Only an explicit save discards them.
    for(const auto& newer:std::vector<std::string>{
        changed("{",R"({"future":{"values":[1,false,null]},)"),
        changed("\"schema_version\":3",R"("schema_version":3,"future":42)"),
        changed("\"mouse\":{",R"("mouse":{"future":true,)"),
        changed("\"invert_y\":true",R"("invert_y":true,"future":false)"),
        changed("\"controller\":{",R"("controller":{"rumble":0.75,)"),
        changed("\"response\":\"linear\"",R"("response":"linear","layout":"alternate")"),
        changed("\"controller\":{",R"("controller":{"gun_aim_marker":true,)") // known in mouse only
    }) {
        write(path,newer);
        const auto compatible=mag_controls_load_profile(path,catalog);
        check(read(path)==newer,"loading a newer profile preserves the original bytes");
        check(mag_controls_save_profile(path,compatible,catalog) && read(path)==good,
              "saving drops only the extra fields and retains every known preference");
    }
    write(path,changed("\"mouse\":{",R"("mouse":{"gun_aim_marker":true,"future":true,)"));
    const auto newerMarker=mag_controls_load_profile(path,catalog,&has_key);
    check(newerMarker.mouse.gun_aim_marker && has_key,"a new field beside Marker does not hide it");
    for(auto older:{legacy,schema2}) {
        older.insert(1,R"("future":true,)");
        write(path,older);
        const auto compatible=mag_controls_load_profile(path,catalog);
        check(compatible.catalog_revision==0 && compatible.mode==InputMode::KBM && read(path)==older,
              "older schemas also tolerate extra fields");
    }
    const std::vector<std::string> malformed={
        changed("\"schema_version\":3","\"schema_version\":2"), // catalog_revision requires schema 3
        schema1WithRemap,
        changed("\"mode\":","\"future_mode\":"),
        changed("\"controller_remap\":","\"future_remap\":"),
        changed("\"catalog_revision\":","\"future_revision\":"),
        changed("\"radians_per_count\":","\"gun_aim_marker\":"),
        changed("\"inner_x\":","\"rumble\":"),
        changed("\"invert_y\":true",R"("invert_y":1,"gun_aim_marker":true)"),
        changed("\"response\":\"linear\"",R"("response":null,"rumble":true)"),
        changed("\"x_gain\":1",R"("x_gain":-1,"rumble":true)"),
        changed("\"mouse\":{",R"("mouse":{"future":[1,],)"),
        changed("\"mouse\":{",R"("mouse":{"future":1,"future":2,)"),
        changed("\"action\":1",R"("modifier":true,"action":1)"),
        changed("\"source\":\"controller\"",R"("source":"controller","modifier":"shift")"),
        changed("\"behavior\":\"toggle\"",R"("modifier":"shift")"),
        changed("\"schema_version\":3","\"schema_version\":4"),
        changed("\"schema_version\":3","\"schema_version\":1.00000000000000001"),
        changed("\"schema_version\":3","\"schema_version\":1e0"),
        changed("\"contexts\":1","\"contexts\":1.00000000000000001"),
        changed("\"action\":1","\"action\":1.00000000000000001"),
        changed("\"schema_version\":3","\"schema_version\":01"),
        changed("\"schema_version\":3","\"schema_version\":1e999"),
        changed("\"mode\":\"kbm\"","\"mode\":true"),
        changed("\"mode\":\"kbm\"","\"mode\":\"kbm\",\"mode\":\"auto\""),
        changed("\"contexts\":1","\"contexts\":1.5"),
        changed("\"response\":\"linear\"","\"response\":\"quadratic\""),
        changed("\"mouse\":{","\"mouse\":{\"gun_aim_marker\":1,"),
        changed("\"mouse\":{","\"mouse\":{\"gun_aim_marker\":\"true\","),
        changed("\"mouse\":{","\"mouse\":{\"gun_aim_marker\":true,\"gun_aim_marker\":false,"),
        std::string(262145,' '), "[[[[[[[[[[0]]]]]]]]]]"
    };
    for(const auto& data:malformed) {
        write(path,data); bool bad=false;
        try { (void)mag_controls_load_profile(path,catalog); } catch(const std::exception&) { bad=true; }
        check(bad && read(path)==data,"invalid profiles must be rejected without overwriting stored data");
    }
    write(path,good);
    auto unknown=good; const auto at=unknown.find("\"action\":1"); check(at!=std::string::npos,"saved action field present");
    unknown.replace(at,10,"\"action\":99"); write(path,unknown);
    bool rejected=false; try { (void)mag_controls_load_profile(path,catalog); } catch(const std::exception&) { rejected=true; }
    check(rejected,"unknown stored action rejected against current catalog");
    write(path,good);
    const auto blocked=root/"blocked"; write(blocked,"parent is a file");
    check(!mag_controls_save_profile(blocked/"controls.json",profile,catalog),"atomic save failure reported");
    check(read(path)==good && read(blocked)=="parent is a file","failed save preserves existing files");
    for(const auto& item:std::filesystem::directory_iterator(root))
        check(item.path().filename().string().find(".next.")==std::string::npos,"temporary save files cleaned");
    check(read_player_preferences_file(old)==original,"legacy settings bytes still load unchanged");
    return 0;
 } catch(const std::exception& error) { std::cerr<<error.what()<<'\n'; return 1; }
}
