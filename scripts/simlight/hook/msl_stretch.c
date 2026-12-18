/* A stretch of frames for the melee project's sim worker (ssbm/sim/worker.py, ssbm/sim/stretch.py): the frames of a
 * worker_core plan where nothing but "record the trace row, apply the same inputs, step" can happen, run here instead
 * of one Python round per frame (2026-11-10: the worker spent ~133 us a frame, 29 of them stepping the game).
 *
 * Python decides what a stretch may cover and stays the authority: before each point the break groups are checked
 * (any group whose conditions all hold ends the stretch before that point: a step's until, a stop or idle condition,
 * a hit reaction's trigger), and the stretch never runs past `limit` points (a step's frame count, a step's max, the
 * plan's n). Breaking early is always exact: Python then handles that point as it always has.
 *
 * Reads reproduce ssbm.sim.memory exactly: a direct float member widened to double; a direct int member read with
 * its native size and signedness, masked to the GC type's width and re-signed; a bitfield read re-packed into the GC
 * byte image (memory._bits_img) and read big-endian as the GC type. Copied into src/runtime by build.sh. */
#include <stdint.h>
#include <string.h>

#define HOOK_API __attribute__((visibility("default")))

int msl_batch_step(void* batch, const void* inputs, void* observations, void* terminals);
void* msl_hook_fighter_ptr(void* api_batch, uint32_t env, int player);

enum { RD_FLOAT = 0, RD_INT = 1, RD_BITS = 2 };
enum { OP_EQ, OP_NE, OP_LT, OP_LE, OP_GT, OP_GE, OP_IN, OP_NOTIN, OP_BAND };

/* one read: 8 int64s [base, kind, a, b, gbits, gsigned, c, d]
 *   float: a = native offset, b = native size (4 or 8)
 *   int:   a = native offset, b = native size, c = native signed
 *   bits:  a = GC offset in the region, b = GC size, c = start of its units in `bits` */
static uint64_t load_le(const uint8_t* p, int n)
{
    uint64_t v = 0;
    for (int i = n - 1; i >= 0; --i) {
        v = (v << 8) | p[i];
    }
    return v;
}

static int64_t gc_int(uint64_t v, int gbits, int gsigned)
{
    if (gbits < 64) {
        v &= (UINT64_C(1) << gbits) - 1;
        if (gsigned && (v >> (gbits - 1)) & 1) {
            return (int64_t) v - (int64_t) (UINT64_C(1) << gbits);
        }
    }
    return (int64_t) v;
}

static double read_one(const int64_t* r, const int64_t* bits)
{
    const uint8_t* base = (const uint8_t*) (intptr_t) r[0];
    int64_t kind = r[1];
    if (kind == RD_FLOAT) {
        if (r[3] == 4) {
            float f;
            memcpy(&f, base + r[2], 4);
            return (double) f;
        }
        double d;
        memcpy(&d, base + r[2], 8);
        return d;
    }
    if (kind == RD_INT) {
        int n = (int) r[3];
        uint64_t u = load_le(base + r[2], n);
        if (r[6] && n < 8 && (u >> (8 * n - 1)) & 1) {
            u |= ~UINT64_C(0) << (8 * n);           /* the native value's sign, before the GC mask */
        }
        return (double) gc_int(u, (int) r[4], (int) r[5]);
    }
    /* bits: units [n_units, (g_off, g_size, n_parts, (n_off, n_size, n_fs, (first, width, signed, g_width, shift)*)*)*] */
    int64_t off = r[2], size = r[3];
    uint8_t img[8] = {0};
    const int64_t* p = bits + r[6];
    int64_t n_units = *p++;
    for (int64_t u = 0; u < n_units; ++u) {
        int64_t g_off = *p++, g_size = *p++, n_parts = *p++;
        uint64_t unit_val = 0;
        for (int64_t q = 0; q < n_parts; ++q) {
            int64_t n_off = *p++, n_size = *p++, n_fs = *p++;
            uint64_t val = load_le(base + n_off, (int) n_size);
            for (int64_t f = 0; f < n_fs; ++f) {
                int64_t first = *p++, width = *p++, sgn = *p++, g_width = *p++, shift = *p++;
                uint64_t m = width >= 64 ? ~UINT64_C(0) : (UINT64_C(1) << width) - 1;
                uint64_t v = (val >> first) & m;
                if (sgn && width > 0 && (v >> (width - 1)) & 1) {
                    v = v - (UINT64_C(1) << width);      /* negative: two's complement, masked below */
                }
                uint64_t gm = g_width >= 64 ? ~UINT64_C(0) : (UINT64_C(1) << g_width) - 1;
                unit_val |= (v & gm) << shift;
            }
        }
        for (int64_t k = 0; k < g_size; ++k) {
            int64_t pos = g_off + k - off;
            if (pos >= 0 && pos < size) {
                img[pos] = (uint8_t) (unit_val >> (8 * (g_size - 1 - k)));
            }
        }
    }
    uint64_t be = 0;
    for (int64_t k = 0; k < size; ++k) {
        be = (be << 8) | img[k];
    }
    return (double) gc_int(be, (int) (8 * size), (int) r[5]);
}

static int cond_holds(double x, int64_t op, const double* vals, int64_t vi, int64_t vn)
{
    switch (op) {
    case OP_EQ: return x == vals[vi];
    case OP_NE: return x != vals[vi];
    case OP_LT: return x < vals[vi];
    case OP_LE: return x <= vals[vi];
    case OP_GT: return x > vals[vi];
    case OP_GE: return x >= vals[vi];
    case OP_IN:
    case OP_NOTIN: {
        int in = 0;
        for (int64_t i = 0; i < vn; ++i) {
            if (x == vals[vi + i]) {
                in = 1;
                break;
            }
        }
        return op == OP_IN ? in : !in;
    }
    case OP_BAND: return (((int64_t) x) & ((int64_t) vals[vi])) != 0;
    }
    return 0;
}

/* groups: [n_groups, (n_conds, (n_terms, read idx*, op, value index, value count)*)*]: any group holding breaks. */
static int any_group(const int64_t* g, const double* rv, const double* vals)
{
    int64_t ng = *g++;
    for (int64_t i = 0; i < ng; ++i) {
        int64_t nc = *g++;
        int all = 1;
        for (int64_t c = 0; c < nc; ++c) {
            int64_t nt = *g++;
            double x = 0.0;
            for (int64_t t = 0; t < nt; ++t) {
                x += rv[*g++];                          /* a sum of reads, left to right from 0 as Python's sum */
            }
            int64_t op = *g++, vi = *g++, vn = *g++;
            if (all && !cond_holds(x, op, vals, vi, vn)) {
                all = 0;
            }
        }
        if (all) {
            return 1;
        }
    }
    return 0;
}

/* Runs up to `limit` points from point j0. Returns the points run (each recorded when j % every == 0, its inputs
 * applied and the frame stepped), or -1 - step result on a step error. flags[0]: a fighter's address changed after
 * the last frame (the caller refreshes); flags[1]: rows written. */
HOOK_API int msl_stretch_run(void* batch, void* inputs, void* obs, void* term, int limit, int j0, int every,
                             int n_reads, int n_trace, const int64_t* reads, const int64_t* bits, const int64_t* groups,
                             const double* vals, int row_size, const int32_t* cyc_len, const int32_t* cyc_k0,
                             const int32_t* cyc_off, const uint8_t* rows, int n_fighters, const int64_t* fighters,
                             double* out_rows, double* scratch, int* flags)
{
    flags[0] = 0;
    flags[1] = 0;
    for (int t = 0; t < limit; ++t) {
        for (int r = 0; r < n_reads; ++r) {
            scratch[r] = read_one(reads + 8 * r, bits);
        }
        if (any_group(groups, scratch, vals)) {
            return t;
        }
        if ((j0 + t) % every == 0) {
            memcpy(out_rows + (size_t) flags[1] * n_trace, scratch, sizeof(double) * (size_t) n_trace);
            flags[1] += 1;
        }
        for (int p = 0; p < 4; ++p) {
            if (cyc_len[p] > 0) {
                int idx = (cyc_k0[p] + t) % cyc_len[p];
                memcpy((uint8_t*) inputs + (size_t) p * row_size, rows + (size_t) (cyc_off[p] + idx) * row_size,
                       (size_t) row_size);
            }
        }
        int res = msl_batch_step(batch, inputs, obs, term);
        if (res != 0) {
            return -1 - res;
        }
        for (int f = 0; f < n_fighters; ++f) {
            if ((int64_t) (intptr_t) msl_hook_fighter_ptr(batch, 0, f) != fighters[f]) {
                flags[0] = 1;
                return t + 1;
            }
        }
    }
    return limit;
}
