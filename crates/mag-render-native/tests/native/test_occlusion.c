/* Scene V6 occlusion query tables: the shared C check and the common entry's
 * dispatch, over an injected CPU ops table. No GPU, device or game input. */
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "mag_render_native_internal.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned submits, reads;
static uint32_t seen_count, seen_flags;
static int submit_v6(void *c,const mag_native_scene_v6 *d,const mag_native_image *t,const MagRenderHostFrame *f,mag_native_ticket *out){
    (void)c;(void)t;(void)f;++submits;seen_count=d->query_count;seen_flags=d->flags;*out=(mag_native_ticket){3,1};return MAG_NATIVE_OK;
}
static int query_results(void *c,mag_native_ticket ticket,uint64_t *out,uint32_t count){
    (void)c;++reads;if(ticket.submission_id!=1)return MAG_NATIVE_STALE;for(uint32_t i=0;i<count;++i)out[i]=10u*i+1u;return MAG_NATIVE_OK;
}
int main(void){
    mag_native_scene_draw draws[3];memset(draws,0,sizeof(draws));
    mag_native_scene_pass passes[2]={{.draws=draws,.draw_count=2},{.draws=draws+2,.draw_count=1}};
    mag_native_scene s={.struct_size=sizeof(s),.abi_version=1,.passes=passes,.pass_count=2};
    mag_native_occlusion_query q[]={{0,0,1,2},{0,1,1,0},{0,2,0,3},{1,0,1,1}};
    /* Sorted, disjoint, in range, slots a permutation: accepted. */
    assert(mag_native_occlusion_validate(&s,q,4,MAG_NATIVE_OCCLUSION_PRECISE)==0);
    assert(mag_native_occlusion_validate(&s,q,4,0)==0);
    /* Empty, unknown flags, oversized. */
    assert(mag_native_occlusion_validate(&s,q,0,0)==MAG_NATIVE_INVALID);
    assert(mag_native_occlusion_validate(&s,NULL,1,0)==MAG_NATIVE_INVALID);
    assert(mag_native_occlusion_validate(&s,q,4,2)==MAG_NATIVE_INVALID);
    assert(mag_native_occlusion_validate(&s,q,MAG_NATIVE_MAX_OCCLUSION_QUERIES+1u,0)==MAG_NATIVE_INVALID);
    /* Unknown pass, range past the pass (also with a wrapping count). */
    q[3].pass=2;assert(mag_native_occlusion_validate(&s,q,4,0)==MAG_NATIVE_INVALID);q[3].pass=1;
    q[3].draw_count=2;assert(mag_native_occlusion_validate(&s,q,4,0)==MAG_NATIVE_INVALID);
    q[3].first_draw=UINT32_MAX;q[3].draw_count=2;assert(mag_native_occlusion_validate(&s,q,4,0)==MAG_NATIVE_INVALID);
    q[3].first_draw=0;q[3].draw_count=1;
    /* Overlap, out-of-order passes, slot reuse and slot range. */
    q[1].first_draw=0;assert(mag_native_occlusion_validate(&s,q,4,0)==MAG_NATIVE_INVALID);q[1].first_draw=1;
    mag_native_occlusion_query swapped[]={{1,0,1,0},{0,0,1,1}};
    assert(mag_native_occlusion_validate(&s,swapped,2,0)==MAG_NATIVE_INVALID);
    q[1].slot=2;assert(mag_native_occlusion_validate(&s,q,4,0)==MAG_NATIVE_INVALID);q[1].slot=0;
    q[1].slot=4;assert(mag_native_occlusion_validate(&s,q,4,0)==MAG_NATIVE_INVALID);q[1].slot=0;
    assert(mag_native_occlusion_validate(&s,q,4,0)==0);

    /* The common entry checks the table before the backend sees it and
     * refuses (UNSUPPORTED) when the backend has no query support. */
    mag_native_ops ops;memset(&ops,0,sizeof(ops));
    static int context;
    mag_native_device *device=mag_native_wrap(&ops,&context);assert(device);
    mag_native_stencil_attachment stencils[2]={{.image=MAG_NATIVE_SCENE_NONE},{.image=MAG_NATIVE_SCENE_NONE}};
    mag_native_scene_v6 v={.struct_size=sizeof(v),.abi_version=6,
        .base={.struct_size=sizeof(v.base),.abi_version=5,.base={.struct_size=sizeof(v.base.base),.abi_version=4,
            .base={.struct_size=sizeof(v.base.base.base),.abi_version=3,.base={sizeof(v.base.base.base.base),2,&s,NULL,0,0}},
            .stencils=stencils,.stencil_count=2}},
        .queries=q,.query_count=4,.flags=MAG_NATIVE_OCCLUSION_PRECISE};
    mag_native_ticket ticket={9,9};
    assert(mag_native_submit_scene_v6(device,&v,NULL,NULL,&ticket)==MAG_NATIVE_UNSUPPORTED&&!ticket.submission_id);
    uint64_t counts[4]={9,9,9,9};
    assert(mag_native_scene_query_results(device,(mag_native_ticket){3,1},counts,4)==MAG_NATIVE_UNSUPPORTED&&!counts[0]);
    ops.submit_scene_v6=submit_v6;ops.scene_query_results=query_results;
    q[0].slot=0;assert(mag_native_submit_scene_v6(device,&v,NULL,NULL,&ticket)==MAG_NATIVE_INVALID&&!submits);q[0].slot=2;
    v.abi_version=5;assert(mag_native_submit_scene_v6(device,&v,NULL,NULL,&ticket)==MAG_NATIVE_INVALID&&!submits);v.abi_version=6;
    v.base.abi_version=6;assert(mag_native_submit_scene_v6(device,&v,NULL,NULL,&ticket)==MAG_NATIVE_INVALID&&!submits);v.base.abi_version=5;
    assert(mag_native_submit_scene_v6(device,&v,NULL,NULL,&ticket)==0&&submits==1&&seen_count==4&&seen_flags==MAG_NATIVE_OCCLUSION_PRECISE);
    assert(ticket.device_generation==3&&ticket.submission_id==1);
    /* Results: argument checks first, then the backend's slot-ordered counts. */
    assert(mag_native_scene_query_results(device,(mag_native_ticket){0,1},counts,4)==MAG_NATIVE_INVALID&&!reads);
    assert(mag_native_scene_query_results(device,ticket,counts,0)==MAG_NATIVE_INVALID&&!reads);
    assert(mag_native_scene_query_results(device,ticket,NULL,4)==MAG_NATIVE_INVALID&&!reads);
    assert(mag_native_scene_query_results(device,ticket,counts,4)==0&&reads==1);
    assert(counts[0]==1&&counts[1]==11&&counts[2]==21&&counts[3]==31);
    assert(mag_native_scene_query_results(device,(mag_native_ticket){3,2},counts,4)==MAG_NATIVE_STALE);
    uint32_t layout[17];assert(mag_native_scene_v6_layout(layout,17)==0&&layout[0]==16&&layout[14]==1&&layout[16]==MAG_NATIVE_OCCLUSION_HELD);
    assert(mag_native_scene_v6_layout(layout,16)==MAG_NATIVE_INVALID);
    free(device);
    puts("occlusion query tables, dispatch and results: passed");
    return 0;
}
