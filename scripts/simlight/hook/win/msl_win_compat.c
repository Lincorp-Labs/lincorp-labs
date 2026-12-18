/* The POSIX calls melee-sim-light's runtime makes, for a native Windows build (melee project, ssbm/sim/native.py; not
 * upstream code). Measured by compiling the pinned source with zig cc for x86_64-windows-gnu: five files use them.
 *   platform/memory.c, platform/native_dat.c   <sys/mman.h>  mmap (anonymous, private), munmap, mprotect
 *   sysdolphin/baselib/id.c                    <dlfcn.h>     dladdr (is this pointer in the library's own image?)
 *   runtime/savestate.c                        <link.h>      dl_iterate_phdr (the library image's address range)
 *   api.c                                      <stdlib.h>    realpath
 * Upstream's sources stay as they are. The build puts three stub headers with those names on the include path, each
 * of which defines its section macro and includes this file; realpath's declaration is force-included everywhere
 * (MSL_WIN_COMPAT_REALPATH). The definitions are compiled once, with MSL_WIN_COMPAT_IMPL. This file sits below
 * scripts/simlight/hook/ so the WSL build (build.sh copies hook/STAR.c, not subfolders) never sees it. */
#ifdef _WIN32

#include <stddef.h>
#include <stdint.h>

#if defined(MSL_WIN_COMPAT_REALPATH) && !defined(MSL_WIN_COMPAT_REALPATH_DONE)
#define MSL_WIN_COMPAT_REALPATH_DONE
/* resolved must be NULL (the only use): a malloc'd absolute path, or NULL when the path does not exist */
char* realpath(const char* path, char* resolved);
#endif

#if defined(MSL_WIN_COMPAT_MMAN) && !defined(MSL_WIN_COMPAT_MMAN_DONE)
#define MSL_WIN_COMPAT_MMAN_DONE
#define PROT_NONE 0
#define PROT_READ 1
#define PROT_WRITE 2
#define PROT_EXEC 4
#define MAP_PRIVATE 2
#define MAP_ANONYMOUS 0x20
#define MAP_FAILED ((void*) -1)
/* anonymous private mappings only (fd -1): zeroed, committed at once (Windows has no overcommit, so the 128 MiB game
 * arena and the 256 MiB DAT arena count against the commit limit from the start; pages are still only backed by
 * memory once touched) */
void* mmap(void* addr, size_t length, int prot, int flags, int fd, long long offset);
int munmap(void* addr, size_t length);
int mprotect(void* addr, size_t length, int prot);
#endif

#if defined(MSL_WIN_COMPAT_DLFCN) && !defined(MSL_WIN_COMPAT_DLFCN_DONE)
#define MSL_WIN_COMPAT_DLFCN_DONE
typedef struct {
    const char* dli_fname;
    void* dli_fbase;
    const char* dli_sname;
    void* dli_saddr;
} Dl_info;
/* non-zero, with dli_fbase the library's base, for an address inside this library's own image; 0 for any other
 * address (id.c only asks whether a pointer and its own anchor share an image) */
int dladdr(const void* addr, Dl_info* info);
#endif

#if defined(MSL_WIN_COMPAT_LINK) && !defined(MSL_WIN_COMPAT_LINK_DONE)
#define MSL_WIN_COMPAT_LINK_DONE
typedef struct {
    uint32_t p_type;
    uintptr_t p_vaddr;
    uintptr_t p_memsz;
} MslWinElf_Phdr;
typedef uint16_t MslWinElf_Half;
#define ElfW(type) MslWinElf_##type
#define PT_LOAD 1
struct dl_phdr_info {
    uintptr_t dlpi_addr;
    const char* dlpi_name;
    const MslWinElf_Phdr* dlpi_phdr;
    MslWinElf_Half dlpi_phnum;
};
/* calls back once, for this library's own image as a single loaded segment [base, base + SizeOfImage) */
int dl_iterate_phdr(int (*callback)(struct dl_phdr_info* info, size_t size, void* data), void* data);
#endif

#ifdef MSL_WIN_COMPAT_IMPL
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <io.h>
#include <stdlib.h>
#include <string.h>

extern IMAGE_DOS_HEADER __ImageBase; /* the linker's symbol for the start of the image this code is linked into */

static void image_range(uintptr_t* base, size_t* size)
{
    const IMAGE_NT_HEADERS* nt =
        (const IMAGE_NT_HEADERS*) ((const uint8_t*) &__ImageBase + __ImageBase.e_lfanew);
    *base = (uintptr_t) &__ImageBase;
    *size = nt->OptionalHeader.SizeOfImage;
}

char* realpath(const char* path, char* resolved)
{
    char* full;
    if (resolved != NULL) {
        return NULL;
    }
    full = _fullpath(NULL, path, 0);
    if (full != NULL && _access(full, 0) != 0) {
        free(full);
        return NULL;
    }
    return full;
}

static DWORD page_protection(int prot)
{
    if (prot & PROT_WRITE) {
        return PAGE_READWRITE;
    }
    return (prot & PROT_READ) ? PAGE_READONLY : PAGE_NOACCESS;
}

void* mmap(void* addr, size_t length, int prot, int flags, int fd, long long offset)
{
    void* p;
    (void) offset;
    if (addr != NULL || fd != -1 || !(flags & MAP_ANONYMOUS) || length == 0) {
        return MAP_FAILED;
    }
    p = VirtualAlloc(NULL, length, MEM_RESERVE | MEM_COMMIT, page_protection(prot));
    return p != NULL ? p : MAP_FAILED;
}

int munmap(void* addr, size_t length)
{
    (void) length; /* always a whole mapping in this code base */
    return VirtualFree(addr, 0, MEM_RELEASE) ? 0 : -1;
}

int mprotect(void* addr, size_t length, int prot)
{
    DWORD old;
    return VirtualProtect(addr, length, page_protection(prot), &old) ? 0 : -1;
}

int dladdr(const void* addr, Dl_info* info)
{
    uintptr_t base;
    size_t size;
    image_range(&base, &size);
    if ((uintptr_t) addr < base || (uintptr_t) addr - base >= size) {
        return 0;
    }
    info->dli_fname = NULL;
    info->dli_fbase = (void*) base;
    info->dli_sname = NULL;
    info->dli_saddr = NULL;
    return 1;
}

int dl_iterate_phdr(int (*callback)(struct dl_phdr_info* info, size_t size, void* data), void* data)
{
    MslWinElf_Phdr segment;
    struct dl_phdr_info info;
    uintptr_t base;
    size_t size;
    image_range(&base, &size);
    segment.p_type = PT_LOAD;
    segment.p_vaddr = 0;
    segment.p_memsz = size;
    info.dlpi_addr = base;
    info.dlpi_name = "";
    info.dlpi_phdr = &segment;
    info.dlpi_phnum = 1;
    return callback(&info, sizeof(info), data);
}
#endif /* MSL_WIN_COMPAT_IMPL */

#endif /* _WIN32 */
