/* Engine hooks for the melee project's sim backend (ssbm.sim): native pointers to the game objects the
 * engine protocol reads and writes (Fighter, its GObj, the static player blocks, the RNG seed), and the
 * motion-state service that ssbm.engine.services gives Dolphin engines (a mailbox read at the entry of the
 * fighter's input proc, Fighter_procInput = Fighter_Spaghetti_8006AD10 in this decomp snapshot, which then
 * calls Fighter_ChangeMotionState; the same call at the same point of the frame as the Dolphin hook).
 * Copied into src/runtime by scripts/simlight/build.sh; not upstream code. */
#include "runtime/scalar.h"
#include "runtime/context.h"
#include "ft/fighter.h"
#include "ft/types.h"
#include "pl/player.h"
#include "lb/lb_00B0.h"
#include "runtime/fighter_pose.h"

#include <stdint.h>
#include <string.h>

#define HOOK_API __attribute__((visibility("default")))

MslCoreMatch* msl_core_batch_match_at(void* batch, uint32_t index);
void* msl_batch_core(void* batch);

static MslCoreMatch* match_of(void* api_batch, uint32_t env)
{
    return msl_core_batch_match_at(msl_batch_core(api_batch), env);
}

HOOK_API void* msl_hook_gobj_ptr(void* api_batch, uint32_t env, int player)
{
    MslCoreMatch* m = match_of(api_batch, env);
    if (m == NULL || player < 0 || player >= MSL_CORE_MAX_PLAYERS) {
        return NULL;
    }
    return m->fighters[player];
}

HOOK_API void* msl_hook_fighter_ptr(void* api_batch, uint32_t env, int player)
{
    Fighter_GObj* g = msl_hook_gobj_ptr(api_batch, env, player);
    return g != NULL ? GET_FIGHTER(g) : NULL;
}

HOOK_API void* msl_hook_static_player_ptr(void* api_batch, uint32_t env, int slot)
{
    MslCoreMatch* m = match_of(api_batch, env);
    if (m == NULL || slot < 0 || slot >= PL_SLOT_MAX) {
        return NULL;
    }
    return &m->source.player.slots[slot];
}

/* the seed the game's random calls draw from (what Dolphin engines write at the symbol "seed") */
HOOK_API void* msl_hook_seed_ptr(void* api_batch, uint32_t env)
{
    MslCoreMatch* m = match_of(api_batch, env);
    return m != NULL ? &m->random_seed : NULL;
}

HOOK_API uint32_t msl_hook_sizes(uint32_t* out, uint32_t n)
{
    uint32_t v[3] = { (uint32_t) sizeof(Fighter), (uint32_t) sizeof(StaticPlayer), (uint32_t) sizeof(HSD_GObj) };
    uint32_t k = n < 3 ? n : 3;
    memcpy(out, v, k * sizeof(uint32_t));
    return 3;
}

/* ---- hurtbox world positions -------------------------------------------------------------------------
 * The GameCube keeps Fighter.hurt_capsules[i].capsule.a_pos / b_pos current every frame; the sim computes them
 * only when a collision check needs them (lbColl_TransformHurt), so the stored ones can be stale. This computes them
 * as lbColl_TransformHurt does, from the capsule's bone and local offsets, into out[6] (a.xyz, b.xyz), without
 * writing anything into the match. ssbm.sim.memory serves reads of those members from it. */
HOOK_API int msl_hook_hurt_world(void* api_batch, uint32_t env, int player, int idx, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    Fighter* fp = msl_hook_fighter_ptr(api_batch, env, player);
    HurtCapsule c;
    if (m == NULL || fp == NULL || idx < 0 || idx >= 15) {
        return -1;
    }
    msl_core_bind_match(m);
    c = fp->hurt_capsules[idx].capsule;
    if (c.bone == NULL) {
        return -2;
    }
    if (!msl_fighter_pose_transform_pair(c.bone, &c.a_offset, &c.b_offset, &c.a_pos, &c.b_pos)) {
        lb_8000B1CC(c.bone, &c.a_offset, &c.a_pos);
        lb_8000B1CC(c.bone, &c.b_offset, &c.b_pos);
    }
    out[0] = c.a_pos.x; out[1] = c.a_pos.y; out[2] = c.a_pos.z;
    out[3] = c.b_pos.x; out[4] = c.b_pos.y; out[5] = c.b_pos.z;
    return 0;
}

/* ---- motion service --------------------------------------------------------------------------------- */
typedef struct {
    MslCoreMatch* match;
    int32_t pending[MSL_CORE_MAX_PLAYERS];
    int32_t msid[MSL_CORE_MAX_PLAYERS];
    uint32_t flags[MSL_CORE_MAX_PLAYERS];
    float start[MSL_CORE_MAX_PLAYERS], speed[MSL_CORE_MAX_PLAYERS], blend[MSL_CORE_MAX_PLAYERS];
    uint32_t served[MSL_CORE_MAX_PLAYERS];
} MotionBox;

enum { MAX_BOXES = 64 };
static MotionBox boxes[MAX_BOXES];

static MotionBox* box_of(MslCoreMatch* m, int create)
{
    int i;
    for (i = 0; i < MAX_BOXES; i++) {
        if (boxes[i].match == m) {
            return &boxes[i];
        }
    }
    if (!create) {
        return NULL;
    }
    for (i = 0; i < MAX_BOXES; i++) {
        if (boxes[i].match == NULL) {
            memset(&boxes[i], 0, sizeof(boxes[i]));
            boxes[i].match = m;
            return &boxes[i];
        }
    }
    return NULL;
}

HOOK_API int msl_hook_request_motion(void* api_batch, uint32_t env, int player, int32_t msid, uint32_t flags,
                                     float start, float speed, float blend)
{
    MslCoreMatch* m = match_of(api_batch, env);
    MotionBox* b;
    if (m == NULL || player < 0 || player >= MSL_CORE_MAX_PLAYERS) {
        return -1;
    }
    b = box_of(m, 1);
    if (b == NULL) {
        return -2;
    }
    b->pending[player] = 1;
    b->msid[player] = msid;
    b->flags[player] = flags;
    b->start[player] = start;
    b->speed[player] = speed;
    b->blend[player] = blend;
    return 0;
}

HOOK_API uint32_t msl_hook_motion_served(void* api_batch, uint32_t env, int player)
{
    MotionBox* b = box_of(match_of(api_batch, env), 0);
    return (b != NULL && player >= 0 && player < MSL_CORE_MAX_PLAYERS) ? b->served[player] : 0;
}

/* called first thing in the fighter's input proc (build.sh patches the call in): a leader with a pending
 * request changes motion state through the game's own function, as the Dolphin services hook does */
void msl_hook_service_poll(Fighter_GObj* gobj)
{
    MslCoreMatch* m = msl_core_context_match;
    MotionBox* b;
    int p;
    if (m == NULL || (b = box_of(m, 0)) == NULL) {
        return;
    }
    for (p = 0; p < MSL_CORE_MAX_PLAYERS; p++) {
        if (m->fighters[p] == gobj && b->pending[p]) {
            b->pending[p] = 0;
            Fighter_ChangeMotionState(gobj, b->msid[p], b->flags[p], b->start[p], b->speed[p], b->blend[p], NULL);
            b->served[p]++;
            return;
        }
    }
}

/* ---- the match camera (for matching video frames) ------------------------------------------------------
 * The sim runs the game's own camera (cm/camera.c) every frame: off-screen damage depends on it. This returns
 * the transform the game would hand its renderer, quake translation included (msl_camera_get_render_transform):
 * out[7] = eye.xyz, interest.xyz, fov (degrees). Read-only. */
extern void msl_camera_get_render_transform(Vec3* position, Vec3* interest, float* fov);

HOOK_API int msl_hook_camera(void* api_batch, uint32_t env, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    Vec3 eye, interest;
    float fov;
    if (m == NULL) {
        return -1;
    }
    msl_core_bind_match(m);
    msl_camera_get_render_transform(&eye, &interest, &fov);
    out[0] = eye.x; out[1] = eye.y; out[2] = eye.z;
    out[3] = interest.x; out[4] = interest.y; out[5] = interest.z;
    out[6] = fov;
    return 0;
}

/* A fighter's camera-subject bone position, out[3]: the point the game projects for the off-screen magnifier
 * (ifMagnify_802FB8C0 -> ftLib_GetScreenPos -> Camera_80030CD8: the subject's x1C). Read-only. */
HOOK_API int msl_hook_subject(void* api_batch, uint32_t env, int player, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    Fighter* fp = msl_hook_fighter_ptr(api_batch, env, player);
    if (m == NULL || fp == NULL || fp->x890_cameraBox == NULL) {
        return -1;
    }
    out[0] = fp->x890_cameraBox->x1C.x; out[1] = fp->x890_cameraBox->x1C.y; out[2] = fp->x890_cameraBox->x1C.z;
    return 0;
}

/* Every hurt capsule of a fighter in one call (a silhouette model): out[15 * 7] = a.xyz, b.xyz and
 * the radius (capsule scale times the fighter's x34_scale.y, as the collision checks use it). Returns the number
 * written; capsules without a bone are skipped. Read-only, the same transform as msl_hook_hurt_world. */
HOOK_API int msl_hook_capsules(void* api_batch, uint32_t env, int player, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    Fighter* fp = msl_hook_fighter_ptr(api_batch, env, player);
    int i, n = 0;
    if (m == NULL || fp == NULL) {
        return -1;
    }
    msl_core_bind_match(m);
    for (i = 0; i < 15; i++) {
        HurtCapsule c = fp->hurt_capsules[i].capsule;
        float* o = out + n * 7;
        if (c.bone == NULL) {
            continue;
        }
        if (!msl_fighter_pose_transform_pair(c.bone, &c.a_offset, &c.b_offset, &c.a_pos, &c.b_pos)) {
            lb_8000B1CC(c.bone, &c.a_offset, &c.a_pos);
            lb_8000B1CC(c.bone, &c.b_offset, &c.b_pos);
        }
        o[0] = c.a_pos.x; o[1] = c.a_pos.y; o[2] = c.a_pos.z;
        o[3] = c.b_pos.x; o[4] = c.b_pos.y; o[5] = c.b_pos.z;
        o[6] = c.scale * fp->x34_scale.y;
        n++;
    }
    return n;
}

/* Each fighter's screen box in one call (a fighter box + clip, in C: a camera solver's inner loop).
 * pic[5] = width, height, cx, cy, shown aspect. out[4 * MSL_CORE_MAX_PLAYERS] = u0, v0, u1, v1 per player. Returns
 * a bit per player whose box has at least 2 pixels inside the picture. The same look-at camera as the Python:
 * up (0, 1, 0), vertical focal length (h / 2) / tan(fov / 2), horizontal = vertical * aspect / 1.2173333. */
#include <math.h>
HOOK_API int msl_hook_boxes(void* api_batch, uint32_t env, const float* pic, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    Vec3 eye, in;
    float fov;
    double fx, fy, fz, n, rx, rz, rn, ux, uy, uz, foc_x, foc_y;
    int player, i, j, mask = 0;
    if (m == NULL) {
        return -1;
    }
    msl_core_bind_match(m);
    msl_camera_get_render_transform(&eye, &in, &fov);
    fx = in.x - eye.x; fy = in.y - eye.y; fz = in.z - eye.z;
    n = sqrt(fx * fx + fy * fy + fz * fz);
    if (n == 0.0) { n = 1.0; }
    fx /= n; fy /= n; fz /= n;
    rx = -fz; rz = fx;
    rn = sqrt(rx * rx + rz * rz);
    if (rn == 0.0) { rn = 1.0; }
    rx /= rn; rz /= rn;
    ux = -rz * fy; uy = rz * fx - rx * fz; uz = rx * fy;
    foc_y = (pic[1] / 2.0) / tan(fov * 0.017453292519943295 / 2.0);
    foc_x = foc_y * pic[4] / 1.2173333;
    for (player = 0; player < MSL_CORE_MAX_PLAYERS; player++) {
        Fighter_GObj* g = m->fighters[player];
        Fighter* fp = g != NULL ? GET_FIGHTER(g) : NULL;
        double u0 = 1e18, v0 = 1e18, u1 = -1e18, v1 = -1e18;
        float* o = out + player * 4;
        o[0] = o[1] = o[2] = o[3] = 0.0F;
        if (fp == NULL) {
            continue;
        }
        for (i = 0; i < 15; i++) {
            HurtCapsule c = fp->hurt_capsules[i].capsule;
            double rad;
            Vec3 pts[2];
            if (c.bone == NULL) {
                continue;
            }
            if (!msl_fighter_pose_transform_pair(c.bone, &c.a_offset, &c.b_offset, &c.a_pos, &c.b_pos)) {
                lb_8000B1CC(c.bone, &c.a_offset, &c.a_pos);
                lb_8000B1CC(c.bone, &c.b_offset, &c.b_pos);
            }
            rad = c.scale * fp->x34_scale.y;
            pts[0] = c.a_pos; pts[1] = c.b_pos;
            for (j = 0; j < 2; j++) {
                double px = pts[j].x - eye.x, py = pts[j].y - eye.y, pz = pts[j].z - eye.z;
                double zc = px * fx + py * fy + pz * fz, u, v, r;
                if (zc < 1e-6) {
                    continue;
                }
                u = pic[2] + foc_x * (px * rx + pz * rz) / zc;
                v = pic[3] - foc_y * (px * ux + py * uy + pz * uz) / zc;
                r = rad * foc_y / zc;
                if (u - r < u0) { u0 = u - r; }
                if (u + r > u1) { u1 = u + r; }
                if (v - r < v0) { v0 = v - r; }
                if (v + r > v1) { v1 = v + r; }
            }
        }
        if (u1 < u0) {
            continue;
        }
        if (u0 < 0.0) { u0 = 0.0; }
        if (v0 < 0.0) { v0 = 0.0; }
        if (u1 > pic[0]) { u1 = pic[0]; }
        if (v1 > pic[1]) { v1 = pic[1]; }
        if (u1 - u0 < 2.0 || v1 - v0 < 2.0) {
            continue;
        }
        o[0] = (float) u0; o[1] = (float) v0; o[2] = (float) u1; o[3] = (float) v1;
        mask |= 1 << player;
    }
    return mask;
}

/* msl_hook_boxes with the picture's own evidence of the camera folded in: n stage landmarks,
 * world[3n] and where the video shows them, seen[2n] (pixels). The landmarks are projected with the sim's camera
 * and a scale + translation (no rotation) is fitted from the projected to the seen ones (least squares; one
 * landmark: translation only; none: nothing), then applied to each fighter's box before clipping. So a camera that
 * is off, because the other fighter's simulated state is, no longer moves this fighter's predicted box: the
 * sim camera supplies the shape, the stage supplies where. fit[4] = scale, tx, ty, rms landmark error after the
 * fit (pixels). Returns the same player bits as msl_hook_boxes. */
HOOK_API int msl_hook_boxes_fit(void* api_batch, uint32_t env, const float* pic, int n, const float* world,
                                const float* seen, float* out, float* fit)
{
    MslCoreMatch* m = match_of(api_batch, env);
    Vec3 eye, in;
    float fov;
    double fx, fy, fz, nn, rx, rz, rn, ux, uy, uz, foc_x, foc_y;
    double sc = 1.0, tx = 0.0, ty = 0.0, rms = 0.0;
    double pu[32], pv[32], qu[32], qv[32];
    int player, i, j, mask = 0, nv = 0;
    if (m == NULL) {
        return -1;
    }
    msl_core_bind_match(m);
    msl_camera_get_render_transform(&eye, &in, &fov);
    fx = in.x - eye.x; fy = in.y - eye.y; fz = in.z - eye.z;
    nn = sqrt(fx * fx + fy * fy + fz * fz);
    if (nn == 0.0) { nn = 1.0; }
    fx /= nn; fy /= nn; fz /= nn;
    rx = -fz; rz = fx;
    rn = sqrt(rx * rx + rz * rz);
    if (rn == 0.0) { rn = 1.0; }
    rx /= rn; rz /= rn;
    ux = -rz * fy; uy = rz * fx - rx * fz; uz = rx * fy;
    foc_y = (pic[1] / 2.0) / tan(fov * 0.017453292519943295 / 2.0);
    foc_x = foc_y * pic[4] / 1.2173333;
    for (i = 0; i < n && nv < 32; i++) {
        double px = world[i * 3] - eye.x, py = world[i * 3 + 1] - eye.y, pz = world[i * 3 + 2] - eye.z;
        double zc = px * fx + py * fy + pz * fz;
        if (zc < 1e-6) {
            continue;
        }
        pu[nv] = pic[2] + foc_x * (px * rx + pz * rz) / zc;
        pv[nv] = pic[3] - foc_y * (px * ux + py * uy + pz * uz) / zc;
        qu[nv] = seen[i * 2]; qv[nv] = seen[i * 2 + 1];
        nv++;
    }
    if (nv == 1) {
        tx = qu[0] - pu[0]; ty = qv[0] - pv[0];
    } else if (nv >= 2) {
        double mpu = 0, mpv = 0, mqu = 0, mqv = 0, num = 0, den = 0;
        for (i = 0; i < nv; i++) { mpu += pu[i]; mpv += pv[i]; mqu += qu[i]; mqv += qv[i]; }
        mpu /= nv; mpv /= nv; mqu /= nv; mqv /= nv;
        for (i = 0; i < nv; i++) {
            num += (pu[i] - mpu) * (qu[i] - mqu) + (pv[i] - mpv) * (qv[i] - mqv);
            den += (pu[i] - mpu) * (pu[i] - mpu) + (pv[i] - mpv) * (pv[i] - mpv);
        }
        if (den > 400.0) {                 /* landmarks at least ~20 px apart: a scale can be read */
            sc = num / den;
            if (sc < 0.5 || sc > 2.0) { sc = 1.0; }
        }
        tx = mqu - sc * mpu; ty = mqv - sc * mpv;
        for (i = 0; i < nv; i++) {
            double du = sc * pu[i] + tx - qu[i], dv = sc * pv[i] + ty - qv[i];
            rms += du * du + dv * dv;
        }
        rms = sqrt(rms / nv);
    }
    if (fit != NULL) {
        fit[0] = (float) sc; fit[1] = (float) tx; fit[2] = (float) ty; fit[3] = (float) rms;
    }
    for (player = 0; player < MSL_CORE_MAX_PLAYERS; player++) {
        Fighter_GObj* g = m->fighters[player];
        Fighter* fp = g != NULL ? GET_FIGHTER(g) : NULL;
        double u0 = 1e18, v0 = 1e18, u1 = -1e18, v1 = -1e18;
        float* o = out + player * 4;
        o[0] = o[1] = o[2] = o[3] = 0.0F;
        if (fp == NULL) {
            continue;
        }
        for (i = 0; i < 15; i++) {
            HurtCapsule c = fp->hurt_capsules[i].capsule;
            double rad;
            Vec3 pts[2];
            if (c.bone == NULL) {
                continue;
            }
            if (!msl_fighter_pose_transform_pair(c.bone, &c.a_offset, &c.b_offset, &c.a_pos, &c.b_pos)) {
                lb_8000B1CC(c.bone, &c.a_offset, &c.a_pos);
                lb_8000B1CC(c.bone, &c.b_offset, &c.b_pos);
            }
            rad = c.scale * fp->x34_scale.y;
            pts[0] = c.a_pos; pts[1] = c.b_pos;
            for (j = 0; j < 2; j++) {
                double px = pts[j].x - eye.x, py = pts[j].y - eye.y, pz = pts[j].z - eye.z;
                double zc = px * fx + py * fy + pz * fz, u, v, r;
                if (zc < 1e-6) {
                    continue;
                }
                u = pic[2] + foc_x * (px * rx + pz * rz) / zc;
                v = pic[3] - foc_y * (px * ux + py * uy + pz * uz) / zc;
                r = rad * foc_y / zc;
                if (u - r < u0) { u0 = u - r; }
                if (u + r > u1) { u1 = u + r; }
                if (v - r < v0) { v0 = v - r; }
                if (v + r > v1) { v1 = v + r; }
            }
        }
        if (u1 < u0) {
            continue;
        }
        u0 = sc * u0 + tx; u1 = sc * u1 + tx; v0 = sc * v0 + ty; v1 = sc * v1 + ty;
        if (u0 < 0.0) { u0 = 0.0; }
        if (v0 < 0.0) { v0 = 0.0; }
        if (u1 > pic[0]) { u1 = pic[0]; }
        if (v1 > pic[1]) { v1 = pic[1]; }
        if (u1 - u0 < 2.0 || v1 - v0 < 2.0) {
            continue;
        }
        o[0] = (float) u0; o[1] = (float) v0; o[2] = (float) u1; o[3] = (float) v1;
        mask |= 1 << player;
    }
    return mask;
}

/* A fighter put somewhere (a tracking mode): the positions as msl_hook_teleport sets them, and with
 * air != 0 a grounded fighter is first taken off the ground through the game's own routines (ftCommon_8007D5D4,
 * then ftCo_Fall_Enter): the ground collision otherwise puts a grounded fighter back on its floor line every frame,
 * so a fighter the video shows launched could not be followed upward. */
#include "ft/ftcommon.h"
#include "ft/chara/ftCommon/ftCo_Fall.h"
HOOK_API int msl_hook_place(void* api_batch, uint32_t env, int player, float x, float y, int air)
{
    MslCoreMatch* m = match_of(api_batch, env);
    Fighter_GObj* g = msl_hook_gobj_ptr(api_batch, env, player);
    Fighter* fp = g != NULL ? GET_FIGHTER(g) : NULL;
    Vec3 v = { x, y, 0.0F };
    if (m == NULL || fp == NULL) {
        return -1;
    }
    msl_core_bind_match(m);
    if (air && fp->ground_or_air == GA_Ground) {
        ftCommon_8007D5D4(fp);
        ftCo_Fall_Enter(g);
    }
    fp->cur_pos = v;
    fp->prev_pos = v;
    fp->coll_data.cur_pos = v;
    fp->coll_data.prev_pos = v;
    fp->coll_data.last_pos = v;
    fp->coll_data.x28_vec = v;
    return 0;
}

/* ---- blast zones (KO checks) -------------------------------------------------------------------------
 * The match's StageInfo.blast_zone (left, right, top, bottom; gr/types.h), which ftCo_800D3158 (ft_0D31.c) checks
 * every frame for a KO. in != NULL: written first (the KO check runs with them pushed far out, so one trace serves
 * every legal stage's zones); out != NULL (6 floats): the current zones, then cam_x_offset and cam_y_offset, which
 * Stage_GetBlastZone*Offset add. A savestate restore brings the stage's own back. */
HOOK_API int msl_hook_blast_zone(void* api_batch, uint32_t env, const float* in, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    if (m == NULL) {
        return -1;
    }
    if (in != NULL) {
        m->source.stage.blast_zone.left = in[0];
        m->source.stage.blast_zone.right = in[1];
        m->source.stage.blast_zone.top = in[2];
        m->source.stage.blast_zone.bottom = in[3];
    }
    if (out != NULL) {
        out[0] = m->source.stage.blast_zone.left;
        out[1] = m->source.stage.blast_zone.right;
        out[2] = m->source.stage.blast_zone.top;
        out[3] = m->source.stage.blast_zone.bottom;
        out[4] = m->source.stage.cam_info.cam_x_offset;   /* Stage_GetBlastZone*Offset add these */
        out[5] = m->source.stage.cam_info.cam_y_offset;
    }
    return 0;
}

/* ---- frozen stage conditions (ssbm.analysis.stagecond: FoD platform heights and Dream
 * Land's wind as fixed conditions, tested in isolation) ----------------------------------------------------------------
 * Through the sim's own Slippi replay path (platform/slippi.c): with a stage event stream enabled, the stage reads
 * the last published value every frame and the source machine keeps only its timers and RNG. FoD: grIzumi's
 * msl_grizumi_apply_replay_platform_height writes the height into the platform, its JObj and its collision each
 * frame (<= -1: sunk, hidden, collision below); index 0 = right platform, 1 = left (Slippi's order). Dream Land:
 * grOldPupupu's wind (xDC, read by fn_802112F4) set to the published direction after the machine, 0 none, 1 left,
 * 2 right. The values live in match->slippi, so savestates carry them.
 * streams: bit 0 FoD, bit 1 Whispy (ORed in). fod: 2 heights, applied where fod_mask has the bit. whispy < 0: kept.
 * out (6): streams, fod height 0, fod height 1, known mask, whispy direction, 0. */
HOOK_API int msl_hook_stage_hold(void* api_batch, uint32_t env, int streams, const float* fod, int fod_mask,
                                 int whispy, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    if (m == NULL) {
        return -1;
    }
    m->slippi.stage_event_streams |= (u8) streams;
    for (int k = 0; k < 2; ++k) {
        if (fod != NULL && (fod_mask & (1 << k)) != 0) {
            m->slippi.fod_platform_height[k] = fod[k];
            m->slippi.fod_platform_known_mask |= (u8) (1 << k);
        }
    }
    if (whispy >= 0) {
        m->slippi.dreamland_whispy_direction = (u8) whispy;
    }
    if (out != NULL) {
        out[0] = (float) m->slippi.stage_event_streams;
        out[1] = m->slippi.fod_platform_height[0];
        out[2] = m->slippi.fod_platform_height[1];
        out[3] = (float) m->slippi.fod_platform_known_mask;
        out[4] = (float) m->slippi.dreamland_whispy_direction;
        out[5] = 0.0F;
    }
    return 0;
}

/* FoD's two side platforms as the stage runs them (grIzumi gv.izumi3): out[0..1] = height (xD0) of the left
 * (xC8 0) and right (xC8 1) platform, out[2..3] = their state (xC4: 0 idle, 1 wait, 2 move, 3 sink, 4 sunk).
 * Read only (ssbm.analysis.stagecond measures the platforms' natural range with it). Returns how many were found. */
HOOK_API int msl_hook_fod_platforms(void* api_batch, uint32_t env, float* out)
{
    MslCoreMatch* m = match_of(api_batch, env);
    int found = 0;
    if (m == NULL) {
        return -1;
    }
    for (int i = 0; i < MSL_CORE_STAGE_GROUND_CAPACITY; ++i) {
        const Ground* g = &m->stage_ground[i];
        if (!m->stage_ground_used[i] || g->map_id != 4) {
            continue;
        }
        int side = g->gv.izumi3.xC8;
        if (side == 0 || side == 1) {
            out[side] = g->gv.izumi3.xD0;
            out[2 + side] = (float) g->gv.izumi3.xC4;
            ++found;
        }
    }
    return found;
}

/* The stage's collision lines as they stand now (mpLib: every joint's floor / ceiling / right wall / left wall
 * ranges, world vertex positions), for ssbm.analysis.stagegeo (map the victim's ECB path once and judge each
 * stage layout from its geometry). out: 8 floats per line: kind (CollLine_* bit), platform
 * (LINE_FLAG_PLATFORM: pass-through), live (joint enabled and line enabled, neither hidden), x0, y0, x1, y1, joint.
 * Returns the number of lines written (at most max). Read only. */
HOOK_API int msl_hook_coll_lines(void* api_batch, uint32_t env, float* out, int max)
{
    MslCoreMatch* m = match_of(api_batch, env);
    if (m == NULL) {
        return -1;
    }
    const MslMpLibState* map = &m->source.mp_lib;
    if (map->data == NULL) {
        return 0;
    }
    int n = 0;
    for (int j = 0; j < map->data->joint_count; ++j) {
        const CollJoint* cj = &map->joints[j];
        const MapJoint* mj = cj->inner;
        int jlive = (cj->flags & CollJoint_Enabled) != 0 && (cj->flags & CollJoint_Hidden) == 0;
        const s16 starts[4] = { mj->floor_start, mj->ceiling_start, mj->right_wall_start, mj->left_wall_start };
        const s16 counts[4] = { mj->floor_count, mj->ceiling_count, mj->right_wall_count, mj->left_wall_count };
        for (int k = 0; k < 4; ++k) {
            for (int i = starts[k]; i < starts[k] + counts[k]; ++i) {
                if (n >= max) {
                    return n;
                }
                const CollLine* ln = &map->lines[i];
                const Vec2* v0 = &map->vertices[ln->x0->v0_idx].pos;
                const Vec2* v1 = &map->vertices[ln->x0->v1_idx].pos;
                int llive = (ln->flags & LINE_FLAG_ENABLED) != 0 && (ln->flags & LINE_FLAG_HIDDEN) == 0;
                float* o = out + 8 * n;
                o[0] = (float) (1 << k);
                o[1] = (ln->flags & LINE_FLAG_PLATFORM) ? 1.0F : 0.0F;
                o[2] = (jlive && llive) ? 1.0F : 0.0F;
                o[3] = v0->x;
                o[4] = v0->y;
                o[5] = v1->x;
                o[6] = v1->y;
                o[7] = (float) j;
                ++n;
            }
        }
    }
    return n;
}
