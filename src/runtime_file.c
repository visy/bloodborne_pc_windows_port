/* Guest file system: PS4 mount points mapped onto host directories.
 *   /app0, /hostapp  -> game package root (read-only by convention)
 *   /temp0, /download0, /data, and mounts added by SaveData -> user directory
 * Guest descriptors are small integers in our own table; stdio 0-2 pass through.
 * Paths containing ".." components are rejected rather than normalized. */
#define _GNU_SOURCE
#include "runtime.h"
#include "save_policy.h"
#include "runtime_savecommit.h"
#include "runtime_exitguard.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#ifdef _WIN32
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <unistd.h>
#include <sys/stat.h>
#include <windows.h>
#include <io.h>
#include <direct.h>
#include <inttypes.h>
#ifndef O_CLOEXEC
#define O_CLOEXEC 0
#endif
#ifndef O_DIRECTORY
#define O_DIRECTORY 0
#endif
#ifndef O_NONBLOCK
#define O_NONBLOCK 0
#endif
#ifndef O_SYNC
#define O_SYNC 0
#endif
#ifndef mkdir
#define mkdir(p, m) _mkdir(p)
#endif
#define fsync(fd) _commit(fd)
#ifndef realpath
#define realpath(N, R) _fullpath(R, N, MAX_PATH)
#endif
/* Fallbacks only: win32_compat.h (through runtime.h) maps pread/pwrite to runtime_win_pread/
 * runtime_win_pwrite already, which made these unused (-Wunused-function). */
#ifndef pread
static ssize_t win_pread(int fd, void *buf, size_t count, int64_t offset) {
    HANDLE h = (HANDLE)_get_osfhandle(fd);
    if (h == INVALID_HANDLE_VALUE) {
        DWORD err = GetLastError();
        fprintf(stderr, "Runtime ERROR: win_pread _get_osfhandle(fd=%d) failed: Win32 error %lu\n", fd, (unsigned long)err);
        return -1;
    }
    OVERLAPPED ov = {0};
    ov.Offset = (DWORD)(offset & 0xFFFFFFFF);
    ov.OffsetHigh = (DWORD)((offset >> 32) & 0xFFFFFFFF);
    DWORD read_bytes = 0;
    DWORD to_read = (DWORD)(count > 0xFFFFFFFFULL ? 0xFFFFFFFFULL : count);
    if (!ReadFile(h, buf, to_read, &read_bytes, &ov)) {
        DWORD err = GetLastError();
        if (err == ERROR_HANDLE_EOF) return 0;
        fprintf(stderr, "Runtime ERROR: ReadFile(fd=%d, offset=%" PRId64 ", count=%zu) failed: Win32 error %lu\n",
                fd, offset, count, (unsigned long)err);
        return -1;
    }
    return (ssize_t)read_bytes;
}
#endif
#ifndef pwrite
static ssize_t win_pwrite(int fd, const void *buf, size_t count, int64_t offset) {
    HANDLE h = (HANDLE)_get_osfhandle(fd);
    if (h == INVALID_HANDLE_VALUE) {
        DWORD err = GetLastError();
        fprintf(stderr, "Runtime ERROR: win_pwrite _get_osfhandle(fd=%d) failed: Win32 error %lu\n", fd, (unsigned long)err);
        return -1;
    }
    OVERLAPPED ov = {0};
    ov.Offset = (DWORD)(offset & 0xFFFFFFFF);
    ov.OffsetHigh = (DWORD)((offset >> 32) & 0xFFFFFFFF);
    DWORD written_bytes = 0;
    DWORD to_write = (DWORD)(count > 0xFFFFFFFFULL ? 0xFFFFFFFFULL : count);
    if (!WriteFile(h, buf, to_write, &written_bytes, &ov)) {
        DWORD err = GetLastError();
        fprintf(stderr, "Runtime ERROR: WriteFile(fd=%d, offset=%" PRId64 ", count=%zu) failed: Win32 error %lu\n",
                fd, offset, count, (unsigned long)err);
        return -1;
    }
    return (ssize_t)written_bytes;
}
#endif
#ifndef pread
#define pread win_pread
#endif
#ifndef pwrite
#define pwrite win_pwrite
#endif
/* Save files and their copies are opened shared (renamable while open, see open_for_commit). */
static int open_host(const char *path, int flags, int mode, int shared) {
    return shared ? runtime_win_open_shared(path, flags, mode) : open(path, flags, mode);
}
#else
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <unistd.h>
#include <sys/stat.h>
#define O_BINARY 0
static int open_host(const char *path, int flags, int mode, int shared) { (void)shared; return open(path, flags, mode); }
#endif
#define ERR(n) ((int32_t)(UINT32_C(0x80020000)|(n)))
#define MAX_FILES 1024
#define MAX_MOUNTS 16

typedef struct { int64_t sec, nsec; } GuestTimespec;
typedef struct {
    uint32_t dev, ino;
    uint16_t mode, nlink;
    uint32_t uid, gid, rdev;
    GuestTimespec atime, mtime, ctime;
    int64_t size, blocks;
    uint32_t blksize, flags, gen;
    int32_t lspare;
    GuestTimespec birthtime;
} GuestStat;
_Static_assert(sizeof(GuestStat)==120,"FreeBSD stat layout");

typedef struct { char *names; size_t count, *offsets; unsigned char *types; } Listing;
/* commit: a save file opened for writing is written to a temporary copy (temp), which replaces
 * the file (commit) in one rename when closed: a crash or a kill mid-save leaves the old file. */
typedef struct { int used, host, dirty; Listing *dir; size_t position; char path[512]; char *commit, *temp; } File;
typedef struct { char guest[64]; char host[512]; } Mount;
static File files[MAX_FILES];
static Mount mounts[MAX_MOUNTS];
static size_t mount_count, opens, reads, writes, missing;
static uint64_t bytes_read, read_ns; /* read_ns: wall time inside the host read calls (BB_LOAD_TRACE) */
/* The newest opens (guest path, host clock), for the loading screen watchdog's report (BB_LOAD_TRACE): a file
 * opened again and again with nothing read is what a stuck load shows. Filled under `lock` at every open. */
#define OPEN_RING 256
static struct { char path[120]; uint64_t ns; } open_ring[OPEN_RING];
static unsigned open_ring_next;
static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;

static int save_path(const char *p) { return p && !strncmp(p,"/savedata",9); }
/* Save activity for the backups (save_policy.h): bumped by every change under /savedataN. */
static uint64_t save_generation;
static void save_changed(void) { __atomic_add_fetch(&save_generation,1,__ATOMIC_SEQ_CST); }
static int temp_name(const char *name) {
    size_t n=strlen(name);
    return n>6 && !strcmp(name+n-6,".bbtmp");
}
/* Copies left by a crash (none of them open): removed when their directory is mounted. */
static void remove_stale_temps(const char *dir,int depth) {
    DIR *d=opendir(dir);
    if (!d) return;
    for (struct dirent *e; (e=readdir(d));) {
        if (e->d_name[0]=='.') continue;
        char path[1024];
        if ((size_t)snprintf(path,sizeof(path),"%s/%s",dir,e->d_name)>=sizeof(path)) continue;
        if (temp_name(e->d_name)) {
            int open_now=0;
            for (int i=3;i<MAX_FILES;++i) if (files[i].used && files[i].temp && !strcmp(files[i].temp,path)) open_now=1;
            if (runtime_savecommit_owns_temp(path)) open_now=1;
            if (!open_now && !unlink(path)) printf("Runtime: removed %s (a save interrupted earlier; the file it would have replaced is intact)\n",path);
        } else if (depth<4) {
#ifdef _WIN32
            struct _stat64 st; /* no d_type in MinGW's dirent */
            if (!_stat64(path,&st) && S_ISDIR(st.st_mode)) remove_stale_temps(path,depth+1);
#else
            if (e->d_type==DT_DIR) remove_stale_temps(path,depth+1);
#endif
        }
    }
    closedir(d);
}

int runtime_file_mount(const char *guest,const char *host) {
    pthread_mutex_lock(&lock);
    for (size_t i=0;i<mount_count;++i) if (!strcmp(mounts[i].guest,guest)) {
        snprintf(mounts[i].host,sizeof(mounts[i].host),"%s",host);
        pthread_mutex_unlock(&lock); return 0;
    }
    if (mount_count==MAX_MOUNTS || strlen(guest)>=64 || strlen(host)>=512) { pthread_mutex_unlock(&lock); return -1; }
    snprintf(mounts[mount_count].guest,64,"%s",guest);
    snprintf(mounts[mount_count].host,512,"%s",host);
    ++mount_count;
    if (save_path(guest)) remove_stale_temps(host,0);
    pthread_mutex_unlock(&lock);
    return 0;
}
void runtime_file_unmount(const char *guest) {
    pthread_mutex_lock(&lock);
    for (size_t i=0;i<mount_count;++i) if (!strcmp(mounts[i].guest,guest)) {
        mounts[i]=mounts[--mount_count]; break;
    }
    pthread_mutex_unlock(&lock);
}
static char user_root[512]="user";
void runtime_file_save_activity(uint64_t *generation,int *open_writes) {
    int n=0;
    pthread_mutex_lock(&lock);
    for (int i=3;i<MAX_FILES;++i) if (files[i].used && files[i].commit) ++n;
    pthread_mutex_unlock(&lock);
    n+=runtime_savecommit_pending();
    *generation=__atomic_load_n(&save_generation,__ATOMIC_SEQ_CST);
    *open_writes=n;
}
static int exit_saves_busy(void) { uint64_t g; int n; runtime_file_save_activity(&g,&n); return n; }
const char *runtime_file_user_dir(void) { return user_root; }
void runtime_file_configure(const char *app0,const char *user) {
    runtime_exitguard_configure(&(ExitGuardOps){.saves_busy=exit_saves_busy});
    char path[600];
    snprintf(user_root,sizeof(user_root),"%s",user);
    runtime_file_mount("/app0",app0);
    runtime_file_mount("/hostapp",app0);
    const char *writable[]={"temp0","download0","data"};
    mkdir(user,0755);
    for (int i=0;i<3;++i) {
        snprintf(path,sizeof(path),"%s/%s",user,writable[i]);
        mkdir(path,0755);
        char guest[32]; snprintf(guest,sizeof(guest),"/%s",writable[i]);
        runtime_file_mount(guest,path);
    }
}
/* zstd081: set by the shim when a folder of converted game files is in use (bbport_zstd_files.cpp). Called for a path under
 * /app0 or /hostapp with the guest path after the mount ("/dvdroot_ps4/chr/x.dcx") and the host path made for it; it
 * may rewrite the host path to the converted file. */
int (*runtime_file_redirect)(const char *rest,char *host,size_t size)=NULL;
/* Resolve a guest path to a host path; returns 0 or a host errno. */
static int translate(const char *guest,char *out,size_t size) {
    if (!guest || !*guest) return ENOENT;
    char buffer[1024];
    if (guest[0]!='/') snprintf(buffer,sizeof(buffer),"/app0/%s",guest);
    else snprintf(buffer,sizeof(buffer),"%s",guest);
    for (const char *p=buffer;(p=strstr(p,".."));p+=2)
        if ((p==buffer || p[-1]=='/') && (p[2]==0 || p[2]=='/')) return EACCES;
    pthread_mutex_lock(&lock);
    size_t best=0; const Mount *m=NULL;
    for (size_t i=0;i<mount_count;++i) {
        size_t n=strlen(mounts[i].guest);
        if (!strncmp(buffer,mounts[i].guest,n) && (buffer[n]=='/' || !buffer[n]) && n>best) { best=n; m=&mounts[i]; }
    }
    int result=0;
    int on_app0=m && (!strcmp(m->guest,"/app0") || !strcmp(m->guest,"/hostapp"));
    if (!m) result=ENOENT;
    else if ((size_t)snprintf(out,size,"%s%s",m->host,buffer+best)>=size) result=ENAMETOOLONG;
    pthread_mutex_unlock(&lock);
    if (result==0 && on_app0 && runtime_file_redirect) runtime_file_redirect(buffer+best,out,size);
    if (result==ENOENT) fprintf(stderr,"Runtime: no mount for guest path %s\n",guest);
    /* BB_FILE_TRACE=1: every guest path the game opens, stats or checks (mods, missing files). */
    static int trace=-1;
    if (trace<0) { const char *t=getenv("BB_FILE_TRACE"); trace=t && t[0]=='1'; }
    if (trace) printf("File trace: %s -> %s\n",guest,result ? "(no mount)" : out);
    return result;
}
/* The PS4's file system ignores case, and the game asks for lower-case names
 * (adhoc/font/dbgfont14h.ccm): files from mods or dumps made elsewhere keep their own case.
 * After a miss, the host path is matched component by component ignoring case; true when it was
 * corrected (same length: only case differs). Only on misses: no cost for found files. */
static int fix_case(char *path) {
#ifdef _WIN32
    (void)path; return 0; /* Windows file lookups already ignore case */
#endif
    if (path[0]!='/') return 0;
    char out[1024]="", trial[1024], part[256];
    const char *p=path;
    while (*p) {
        while (*p=='/') ++p;
        if (!*p) break;
        const char *end=strchr(p,'/');
        size_t len=end ? (size_t)(end-p) : strlen(p);
        if (len>=sizeof(part)) return 0;
        memcpy(part,p,len); part[len]=0;
        if ((size_t)snprintf(trial,sizeof(trial),"%s/%s",out,part)>=sizeof(trial)) return 0;
        if (access(trial,F_OK)) {
            DIR *d=opendir(out[0] ? out : "/");
            if (!d) return 0;
            int found=0;
            for (struct dirent *e;(e=readdir(d));)
                if (!strcasecmp(e->d_name,part)) { snprintf(trial,sizeof(trial),"%s/%s",out,e->d_name); found=1; break; }
            closedir(d);
            if (!found) return 0;
        }
        memcpy(out,trial,strlen(trial)+1);
        p+=len;
    }
    if (!strcmp(out,path) || strlen(out)!=strlen(path)) return 0;
    memcpy(path,out,strlen(out)+1);
    return 1;
}
static int host_flags(int flags) {
    int r;
    switch (flags&3) { case 0: r=O_RDONLY; break; case 1: r=O_WRONLY; break; default: r=O_RDWR; }
    if (flags&0x4) r|=O_NONBLOCK;
    if (flags&0x8) r|=O_APPEND;
    if (flags&0x80) r|=O_SYNC;
    if (flags&0x200) r|=O_CREAT;
    if (flags&0x400) r|=O_TRUNC;
    if (flags&0x800) r|=O_EXCL;
    if (flags&0x20000) r|=O_DIRECTORY;
#ifdef _WIN32
    return r|O_CLOEXEC|O_BINARY;
#else
    return r|O_CLOEXEC;
#endif
}
static void free_listing(Listing *l) { if (l) { free(l->names); free(l->offsets); free(l->types); free(l); } }
static Listing *list_directory(const char *path) {
    runtime_savecommit_wait_dir(path); /* a save file renamed in the background shows up in the listing */
    DIR *d=opendir(path);
    if (!d) return NULL;
    Listing *l=calloc(1,sizeof(*l));
    size_t capacity=0,bytes=0,cap_names=0;
    struct dirent *e;
    while (l && (e=readdir(d))) {
        if (temp_name(e->d_name)) continue;
        size_t n=strlen(e->d_name)+1;
        if (l->count==capacity) {
            capacity=capacity ? capacity*2 : 64;
            l->offsets=realloc(l->offsets,capacity*sizeof(size_t));
            l->types=realloc(l->types,capacity);
        }
        if (bytes+n>cap_names) { cap_names=(bytes+n)*2; l->names=realloc(l->names,cap_names); }
        if (!l->offsets || !l->types || !l->names) { fputs("Out of memory listing directory\n",stderr); exit(1); }
        memcpy(l->names+bytes,e->d_name,n);
        l->offsets[l->count]=bytes;
#ifdef _WIN32
        unsigned char type=0;
        char full[2048];
        snprintf(full,sizeof(full),"%s/%s",path,e->d_name);
        struct _stat64 entry;
        if (!_stat64(full,&entry)) {
            type=S_ISDIR(entry.st_mode) ? 4 : S_ISREG(entry.st_mode) ? 8 : 0;
        }
        l->types[l->count]=type;
#else
        unsigned char type=e->d_type;
        if (type==DT_LNK || type==DT_UNKNOWN) {
            struct stat entry;
            if (!fstatat(dirfd(d),e->d_name,&entry,0))
                type=S_ISDIR(entry.st_mode) ? DT_DIR : S_ISREG(entry.st_mode) ? DT_REG : type;
        }
        l->types[l->count]=type==DT_DIR ? 4 : type==DT_REG ? 8 : type==DT_LNK ? 10 : 0;
#endif
        ++l->count; bytes+=n;
    }
    closedir(d);
    return l;
}
#ifdef _WIN32
static void convert_stat(const struct _stat64 *s,GuestStat *g) {
    memset(g,0,sizeof(*g));
    g->dev=(uint32_t)s->st_dev; g->ino=(uint32_t)s->st_ino;
    g->mode=(uint16_t)s->st_mode; g->nlink=(uint16_t)s->st_nlink;
    g->size=s->st_size; g->blocks=(s->st_size+511)/512; g->blksize=4096;
    g->atime=(GuestTimespec){s->st_atime,0};
    g->mtime=(GuestTimespec){s->st_mtime,0};
    g->ctime=(GuestTimespec){s->st_ctime,0};
    g->birthtime=g->ctime;
}
#else
static void convert_stat(const struct stat *s,GuestStat *g) {
    memset(g,0,sizeof(*g));
    g->dev=(uint32_t)s->st_dev; g->ino=(uint32_t)s->st_ino;
    g->mode=(uint16_t)s->st_mode; g->nlink=(uint16_t)s->st_nlink;
    g->size=s->st_size; g->blocks=s->st_blocks; g->blksize=(uint32_t)s->st_blksize;
    g->atime=(GuestTimespec){s->st_atim.tv_sec,s->st_atim.tv_nsec};
    g->mtime=(GuestTimespec){s->st_mtim.tv_sec,s->st_mtim.tv_nsec};
    g->ctime=(GuestTimespec){s->st_ctim.tv_sec,s->st_ctim.tv_nsec};
    g->birthtime=g->ctime;
}
#endif
static File *get(int fd) {
    if (fd<3 || fd>=MAX_FILES || !files[fd].used) return NULL;
    return &files[fd];
}
/* BB_AUDIO_TRACE=1: sound file opens and failed reads (missing game sounds). */
static int audio_trace(void) { static int v=-1; if (v<0) { const char *e=getenv("BB_AUDIO_TRACE"); v=e && e[0]=='1'; } return v; }
/* BB_SAVE_TRACE=1: every operation on save files (/savedataN). */
static int save_trace(void) { static int v=-1; if (v<0) { const char *e=getenv("BB_SAVE_TRACE"); v=e && e[0]=='1'; } return v; }
/* Save-file steps that block the calling (game) thread: logged when one takes over BB_SLOW_IO_MS (default
 * 100 ms; 0 = never). Slow disks, sync clients and low memory show here as a frozen guest. */
static uint64_t slow_io_ns(void) {
    static int64_t v=-2;
    if (v==-2) { const char *e=getenv("BB_SLOW_IO_MS"); v=e && *e ? atoll(e) : 100; }
    return v>0 ? (uint64_t)v*1000000ull : 0;
}
static void slow_io_note(const char *what,const char *path,uint64_t t0,uint64_t t1) {
    uint64_t lim=slow_io_ns();
    if (lim && t1-t0>=lim) {
        const char *b=path ? strrchr(path,'/') : NULL;
        if (!b) b=path ? strrchr(path,'\\') : NULL;
        printf("Slow save IO: %s %s took %.1f ms\n",what,b ? b+1 : path ? path : "",(double)(t1-t0)/1e6);
        fflush(stdout);
    }
}
/* Game mounts (including linked mod overlays) are read-only. Saves use other mounts. */
static int game_path(const char *p) {
    if (!p || !*p) return 0;
    if (*p!='/') return 1;
    return (!strncmp(p,"/app0",5) && (!p[5] || p[5]=='/')) ||
           (!strncmp(p,"/hostapp",8) && (!p[8] || p[8]=='/'));
}
/* Saves (/savedataN): see File. The copy starts as the old file unless the open truncates. */
static unsigned temp_serial;
static int copy_contents(int from,int to) {
    char buffer[65536];
    for (;;) {
        ssize_t n=read(from,buffer,sizeof(buffer));
        if (n<0 && errno==EINTR) continue;
        if (n<=0) return n<0 ? -1 : 0;
        for (ssize_t done=0; done<n;) {
            ssize_t w=write(to,buffer+done,(size_t)(n-done));
            if (w<0 && errno==EINTR) continue;
            if (w<0) return -1;
            done+=w;
        }
    }
}
/* A save file open for writing is its copy to the operations by path too (the game stats the
 * file it is writing, which may not exist yet: it renames the old one to its backup first). */
static void current_copy(char *path,size_t size,int write) {
    pthread_mutex_lock(&lock);
    for (int i=3;i<MAX_FILES;++i)
        if (files[i].used && files[i].commit && !strcmp(files[i].commit,path)) { snprintf(path,size,"%s",files[i].temp); files[i].dirty|=write; break; }
    pthread_mutex_unlock(&lock);
}
/* Returns the descriptor of the copy, or -(errno). */
static int open_for_commit(const char *path,const char *source,int flags,int mode,char **commit,char **temp) {
    int hf=host_flags(flags);
    struct stat s;
    int exists=!stat(source,&s);
    if (exists && !S_ISREG(s.st_mode)) { int h=open_host(path,hf,mode ? mode : 0644,1); return h<0 ? -errno : h; }
    if (exists && (hf&O_CREAT) && (hf&O_EXCL)) return -EEXIST;
    if (!exists && !(hf&O_CREAT)) return -ENOENT;
    size_t n=strlen(path)+32;
    char *t=malloc(n), *c=strdup(path);
    if (!t || !c) { free(t); free(c); return -ENOMEM; }
    snprintf(t,n,"%s.%u.bbtmp",path,__atomic_add_fetch(&temp_serial,1,__ATOMIC_RELAXED));
    int out=open_host(t,O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC|O_BINARY,exists ? (int)(s.st_mode&07777) : mode ? mode : 0644,1);
    int e=out<0 ? errno : 0;
    if (!e && exists && !(hf&O_TRUNC)) {
        int in=open_host(source,O_RDONLY|O_CLOEXEC|O_BINARY,0,1);
        if (in<0 || copy_contents(in,out)) e=errno ? errno : EIO;
        if (in>=0) close(in);
    }
    if (out>=0) close(out);
    int host=e ? -1 : open_host(t,hf&~(O_CREAT|O_EXCL|O_TRUNC),0,1);
    if (host<0) {
        if (!e) e=errno;
        unlink(t); free(t); free(c);
        return -e;
    }
    *commit=c; *temp=t;
    return host;
}
static void sync_directory(const char *file) {
#ifdef _WIN32
    (void)file; return; /* the rename itself is MOVEFILE_WRITE_THROUGH (runtime_win_rename) */
#endif
    char dir[1024];
    snprintf(dir,sizeof(dir),"%s",file);
    char *slash=strrchr(dir,'/');
    if (!slash) return;
    *slash=0;
    int d=open(dir,O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    if (d>=0) { fsync(d); close(d); }
}
static int commit_file(const File *f) {
    if (!f->dirty) { close(f->host); unlink(f->temp); return 0; } /* opened for writing, not written */
    if (runtime_savecommit_enabled()) {
        static int configured;
        if (!configured) {
            runtime_savecommit_configure(&(SaveCommitOps){.fix=runtime_savepolicy_world_fix_file,.note=slow_io_note,.now=host_monotonic_ns});
            configured=1;
        }
        /* BB_SAVE_COMMIT_ASYNC=1, in the background: the flush to disk and the rename can take seconds on a
         * slow or synced folder. Looking at the file by path waits for them; the process end flushes them. */
        char *temp=strdup(f->temp), *commit=strdup(f->commit);
        if (!temp || !commit) { free(temp); free(commit); return runtime_savecommit_run(f->host,f->temp,f->commit); }
        return runtime_savecommit_submit(f->host,temp,commit);
    }
    uint64_t t0=host_monotonic_ns();
    int e=fsync(f->host) ? errno : 0;
    close(f->host);
    uint64_t t1=host_monotonic_ns();
    slow_io_note("commit: flush to disk",f->commit,t0,t1);
    /* A party guest's character save written in the host's world keeps the own world's state. */
    if (!e) runtime_savepolicy_world_fix_file(f->temp,f->commit);
    uint64_t t2=host_monotonic_ns();
    slow_io_note("commit: party world fix",f->commit,t1,t2);
    if (!e && rename(f->temp,f->commit)) e=errno;
    uint64_t t3=host_monotonic_ns();
    slow_io_note("commit: rename",f->commit,t2,t3);
    if (e) {
        fprintf(stderr,"Runtime: save file %s not replaced (%s); the old one is kept\n",f->path,strerror(e));
        unlink(f->temp);
        return -e;
    }
    sync_directory(f->commit);
    return 0;
}
/* All operations return >=0 or -(host errno); wrappers adapt the convention. */
static int64_t do_open(const char *guest,int flags,int mode) {
    if (game_path(guest) && (flags & (3|0x8|0x200|0x400|0x800))) return -EROFS;
    char path[1024];
    int e=translate(guest,path,sizeof(path));
    if (e) return -e;
    char *commit=NULL, *temp=NULL, current[1024];
    snprintf(current,sizeof(current),"%s",path);
    if (save_path(guest)) current_copy(current,sizeof(current),0);
    int host=-1;
    Listing *dir=NULL;
#ifdef _WIN32
    /* _open cannot open a directory: a handle with backup semantics instead. */
    struct _stat64 s;
    if (!_stat64(current,&s) && S_ISDIR(s.st_mode)) {
        HANDLE h = CreateFileA(current, FILE_LIST_DIRECTORY, FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                               NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
        if (h != INVALID_HANDLE_VALUE) {
            host = _open_osfhandle((intptr_t)h, _O_RDONLY);
        } else {
            DWORD err = GetLastError();
            fprintf(stderr, "Runtime WARNING: CreateFileA(dir '%s') failed: Win32 error %lu\n", current, (unsigned long)err);
        }
        if (host >= 0) dir = list_directory(current);
    }
#else
    struct stat s;
#endif
    if (host < 0) {
        if (save_path(guest) && (flags&3)) {
            uint64_t t0=host_monotonic_ns();
            host=open_for_commit(path,current,flags,mode,&commit,&temp);
            slow_io_note("open (copy of the old file)",path,t0,host_monotonic_ns());
            save_changed();
            if (host<0) { errno=-host; host=-1; }
        } else {
            host=open_host(current,host_flags(flags),mode ? mode : 0644,save_path(guest));
            if (host<0 && errno==ENOENT && !(flags&0x200) && !save_path(guest) && fix_case(current)) {
                host=open_host(current,host_flags(flags),mode ? mode : 0644,0);
                snprintf(path,sizeof(path),"%s",current); // the directory listing below uses it
            }
        }
        if (save_trace() && save_path(guest))
            printf("Save trace: open(%s, flags 0x%x) -> host %d%s%s\n",guest,flags,host,temp ? ", copy " : "",temp ? temp : "");
        if (host<0) {
            e=errno;
            if (e==ENOENT) { ++missing; printf("Runtime: open(%s) -> not found\n",guest); }
#ifdef _WIN32
            else {
                DWORD win_err = GetLastError();
                fprintf(stderr, "Runtime ERROR: open('%s' -> '%s', flags=0x%x) failed: errno=%d, Win32 error %lu\n",
                        guest, current, flags, e, (unsigned long)win_err);
            }
#endif
            return -e;
        }
#ifdef _WIN32
        if (!_fstat64(host,&s) && S_ISDIR(s.st_mode)) dir=list_directory(path);
#else
        if (!fstat(host,&s) && S_ISDIR(s.st_mode)) dir=list_directory(path);
#endif
    }
    pthread_mutex_lock(&lock);
    int fd=-1;
    for (int i=3;i<MAX_FILES;++i) if (!files[i].used) { fd=i; break; }
    if (fd<0) {
        pthread_mutex_unlock(&lock); close(host); free_listing(dir);
        if (temp) unlink(temp);
        free(commit); free(temp); return -EMFILE;
    }
    files[fd]=(File){.used=1,.host=host,.dir=dir,.commit=commit,.temp=temp};
    snprintf(files[fd].path,sizeof(files[fd].path),"%s",guest);
    ++opens;
    snprintf(open_ring[open_ring_next%OPEN_RING].path,sizeof(open_ring[0].path),"%s",guest);
    open_ring[open_ring_next%OPEN_RING].ns=host_monotonic_ns();
    ++open_ring_next;
    pthread_mutex_unlock(&lock);
    CHECK_LOW_ADDR((uintptr_t)fd);
    if (audio_trace() && strstr(guest,"sound/")) printf("Audio trace: open(%s) -> fd %d, %lld bytes\n",guest,fd,(long long)s.st_size);
    const char *mod_trace=getenv("BB_MOD_TRACE"), *mod_root=getenv("BB_MODS_DIR");
    if (mod_trace && mod_trace[0]=='1' && mod_root) {
        char actual[PATH_MAX],root[PATH_MAX];
        static unsigned traced;
        if (realpath(path,actual) && realpath(mod_root,root)) {
            size_t n=strlen(root);
            if (!strncmp(actual,root,n) && actual[n]=='/' &&
                __atomic_fetch_add(&traced,1,__ATOMIC_RELAXED)<32)
                printf("Mods: open %s -> %s\n",guest,actual);
        }
    }
    if (save_trace() && save_path(guest)) printf("Save trace: open(%s) -> fd %d\n",guest,fd);
    return fd;
}
static int64_t do_close(int fd) {
    if (fd>=0 && fd<3) return 0;
    pthread_mutex_lock(&lock);
    File *f=get(fd);
    if (!f) { pthread_mutex_unlock(&lock); return -EBADF; }
    File closed=*f;
    *f=(File){0};
    pthread_mutex_unlock(&lock);
    free_listing(closed.dir);
    int result=0;
    if (closed.temp) { result=commit_file(&closed); save_changed(); }
    else close(closed.host);
    if (save_trace() && save_path(closed.path))
        printf("Save trace: close(fd %d, %s)%s -> %d\n",fd,closed.path,closed.temp ? closed.dirty ? " commit" : " unwritten" : "",result);
    free(closed.commit); free(closed.temp);
    return result;
}
static int host_fd(int fd) {
    if (fd>=0 && fd<3) return fd;
    File *f=get(fd);
    return f ? f->host : -1;
}
static int host_fd_written(int fd) {
    if (fd>=0 && fd<3) return fd;
    File *f=get(fd);
    if (!f) return -1;
    if (!f->dirty && save_trace() && save_path(f->path)) printf("Save trace: first write to fd %d (%s)\n",fd,f->path);
    f->dirty=1;
    return f->host;
}
/* The GPU side is told of the write first (runtime_memory_note_write: its tracking unprotects the
 * range). Pages protected again meanwhile would make the kernel's copy fail with EFAULT instead
 * of faulting to our handler: a user-mode write to each page first goes through the handler. */
static void touch_for_write(void *buffer,uint64_t size) {
    if (!size) return;
    uintptr_t p=(uintptr_t)buffer & ~(uintptr_t)4095, end=(uintptr_t)buffer+size;
    for (; p<end; p+=4096) {
        volatile unsigned char *b=(volatile unsigned char *)(p<(uintptr_t)buffer ? (uintptr_t)buffer : p);
        *b=*b;
    }
}
/* A page protected again between the touch and the kernel's copy (the GPU side re-arms its write
 * traps): EFAULT with nothing read. Touched again, the read is tried again a few times. */
/* Credit: Jgamrot/yharnam-pc 1e6fb99 (GPL-2.0-or-later), ported by intent. On Windows pread/pwrite
 * move the descriptor's file offset and put it back (win32_compat.c positional()); a read, write or
 * lseek of another thread in between used or lost the wrong offset, and the game reads its archives
 * both ways (map pieces loaded without model or collision). Everything that uses the offset holds
 * the descriptor's lock. BB_FILE_OFFSET_LOCK=0 restores the old unlocked behaviour. */
#ifdef _WIN32
static SRWLOCK offset_locks[MAX_FILES];
static int offset_lock_on(void) {
    static int on=-1;
    if (on<0) { const char *e=getenv("BB_FILE_OFFSET_LOCK"); on=!(e && e[0]=='0'); }
    return on;
}
static int offset_lock(int fd) {
    if (fd<3 || fd>=MAX_FILES || !offset_lock_on()) return 0;
    AcquireSRWLockExclusive(&offset_locks[fd]);
    return 1;
}
static void offset_unlock(int fd,int held) { if (held) ReleaseSRWLockExclusive(&offset_locks[fd]); }
#else
static int offset_lock(int fd) { (void)fd; return 0; }
static void offset_unlock(int fd,int held) { (void)fd; (void)held; }
#endif
static ssize_t read_retrying(int fd,int h,void *buffer,uint64_t size,int64_t offset,int positional) {
    ssize_t n=-1;
    for (int attempt=0; attempt<8; ++attempt) {
#ifdef _WIN32
        /* ReadFile into a page the GPU side protected again fails with ERROR_NOACCESS (the
         * vectored handler never sees kernel-mode copies). Callers pass at most 1 GiB to read(). */
        errno=0; SetLastError(0);
        int held=offset_lock(fd);
        n=positional ? pread(h,buffer,size,offset) : read(h,buffer,(unsigned int)size);
        int e=errno; DWORD we=GetLastError();
        offset_unlock(fd,held);
        errno=e; SetLastError(we);
        if (n>=0 || (errno!=EFAULT && GetLastError()!=ERROR_NOACCESS)) break;
#else
        n=positional ? pread(h,buffer,size,offset) : read(h,buffer,size);
        if (n>=0 || errno!=EFAULT) break;
#endif
        touch_for_write(buffer,size);
    }
    return n;
}
static int64_t do_read(int fd,void *buffer,uint64_t size) {
    int h=host_fd(fd);
    if (h<0) return -EBADF;
    runtime_memory_note_write((uintptr_t)buffer,size);
    touch_for_write(buffer,size);
#ifdef _WIN32
    uint64_t total_read = 0;
    uint64_t t0=host_monotonic_ns();
    while (total_read < size) {
        size_t chunk = (size - total_read > 0x40000000ULL) ? 0x40000000ULL : (size_t)(size - total_read);
        int n = (int)read_retrying(fd, h, (char *)buffer + total_read, chunk, 0, 0);
        if (n < 0) {
            int e = errno;
            DWORD werr = GetLastError();
            fprintf(stderr, "Runtime ERROR: read(fd %d, chunk %zu) failed: errno %d, Win32 error %lu\n",
                    fd, chunk, e, (unsigned long)werr);
            if (audio_trace()) printf("Audio trace: read(fd %d, %llu) failed, errno %d\n",fd,(unsigned long long)size,e);
            return -e;
        }
        if (n == 0) break;
        total_read += (uint64_t)n;
    }
    __atomic_add_fetch(&read_ns,host_monotonic_ns()-t0,__ATOMIC_RELAXED);
    if (total_read>0) runtime_memory_note_write((uintptr_t)buffer,total_read); /* and once the data is there */
    __atomic_add_fetch(&reads,1,__ATOMIC_RELAXED); __atomic_add_fetch(&bytes_read,total_read,__ATOMIC_RELAXED);
    return (int64_t)total_read;
#else
    ssize_t n=read_retrying(fd,h,buffer,size,0,0);
    if (n<0) { if (audio_trace()) printf("Audio trace: read(fd %d, %llu) failed, errno %d\n",fd,(unsigned long long)size,errno); return -errno; }
    if (n>0) runtime_memory_note_write((uintptr_t)buffer,(uint64_t)n); /* and once the data is there */
    __atomic_add_fetch(&reads,1,__ATOMIC_RELAXED); __atomic_add_fetch(&bytes_read,(uint64_t)n,__ATOMIC_RELAXED);
    return n;
#endif
}
static int64_t do_pread(int fd,void *buffer,uint64_t size,int64_t offset) {
    int h=host_fd(fd);
    if (h<0) return -EBADF;
    runtime_memory_note_write((uintptr_t)buffer,size);
    touch_for_write(buffer,size);
    uint64_t t0=host_monotonic_ns();
    ssize_t n=read_retrying(fd,h,buffer,size,offset,1);
    __atomic_add_fetch(&read_ns,host_monotonic_ns()-t0,__ATOMIC_RELAXED);
    if (n<0) {
        int e = errno;
#ifdef _WIN32
        DWORD werr = GetLastError();
        if (e == 0) e = EIO; /* win_pread reports through GetLastError only */
        fprintf(stderr, "Runtime ERROR: pread(fd %d, size %llu, offset %lld) failed: errno %d, Win32 error %lu\n",
                fd, (unsigned long long)size, (long long)offset, e, (unsigned long)werr);
#endif
        if (audio_trace()) printf("Audio trace: pread(fd %d, %llu @%lld) failed, errno %d\n",fd,(unsigned long long)size,(long long)offset,e);
        return -e;
    }
    if (n>0) runtime_memory_note_write((uintptr_t)buffer,(uint64_t)n); /* and once the data is there */
    __atomic_add_fetch(&reads,1,__ATOMIC_RELAXED); __atomic_add_fetch(&bytes_read,(uint64_t)n,__ATOMIC_RELAXED);
    return n;
}
/* Pages the GPU side keeps without access (data newer in VRAM, runtime_memory_trap reasons from
 * 16 up) would make the kernel's copy fail with EFAULT: a user-mode read of each page first goes
 * through the handler, which copies the data back. */
static void touch_for_read(const void *buffer,uint64_t size) {
    if (!size) return;
    uintptr_t p=(uintptr_t)buffer & ~(uintptr_t)4095, end=(uintptr_t)buffer+size;
    for (; p<end; p+=4096)
        (void)*(volatile const unsigned char *)(p<(uintptr_t)buffer ? (uintptr_t)buffer : p);
}
static int64_t do_write(int fd,const void *buffer,uint64_t size) {
    int h=host_fd_written(fd);
    if (h<0) return -EBADF;
    touch_for_read(buffer,size);
    int held=offset_lock(fd);
    ssize_t n=write(h,buffer,size);
    int e=errno;
    offset_unlock(fd,held);
    if (n<0) return -e;
    __atomic_add_fetch(&writes,1,__ATOMIC_RELAXED);
    return n;
}
static int64_t do_pwrite(int fd,const void *buffer,uint64_t size,int64_t offset) {
    /* stdin/stdout/stderr are the harness's log (a file shared with run.bat and the launcher):
     * a positional write there would overwrite earlier output; append instead. */
    if (fd>=0 && fd<3) return do_write(fd,buffer,size);
    int h=host_fd_written(fd);
    if (h<0) return -EBADF;
    touch_for_read(buffer,size);
    int held=offset_lock(fd);
    ssize_t n=pwrite(h,buffer,size,offset);
    int e=errno;
    offset_unlock(fd,held);
    return n<0 ? -e : n;
}
static int64_t do_lseek(int fd,int64_t offset,int whence) {
    if (save_trace()) { File *t=get(fd); if (t && save_path(t->path)) printf("Save trace: lseek(fd %d, %lld, %d)\n",fd,(long long)offset,whence); }
    File *f=get(fd);
    if (!f) return -EBADF;
    if (whence<0 || whence>2) return -EINVAL;
    if (f->dir) {
        /* Directory offsets are entry indices for getdirentries. */
        if (whence==0 && offset>=0) { f->position=(size_t)offset; return offset; }
        return -EINVAL;
    }
#ifdef _WIN32
    int held = offset_lock(fd);
    int64_t r = _lseeki64(f->host, offset, whence);
    int lerr = errno;
    offset_unlock(fd, held);
    if (r < 0) {
        int e = lerr;
        DWORD werr = GetLastError();
        fprintf(stderr, "Runtime ERROR: _lseeki64(fd %d, offset %lld, whence %d) failed: errno %d, Win32 error %lu\n",
                fd, (long long)offset, whence, e, (unsigned long)werr);
        return -e;
    }
    return r;
#else
    off_t r=lseek(f->host,offset,whence);
    return r<0 ? -errno : r;
#endif
}
static int64_t do_fstat(int fd,GuestStat *out) {
    if (save_trace()) { File *t=get(fd); if (t && save_path(t->path)) printf("Save trace: fstat(fd %d)\n",fd); }
    int h=host_fd(fd);
    if (h<0) return -EBADF;
    if (!out) return -EFAULT;
#ifdef _WIN32
    struct _stat64 s;
    if (_fstat64(h,&s)) {
        int e = errno;
        DWORD werr = GetLastError();
        fprintf(stderr, "Runtime ERROR: _fstat64(fd %d) failed: errno %d, Win32 error %lu\n", fd, e, (unsigned long)werr);
        return -e;
    }
    convert_stat(&s,out); return 0;
#else
    struct stat s;
    if (fstat(h,&s)) return -errno;
    convert_stat(&s,out); return 0;
#endif
}
static int64_t do_stat(const char *guest,GuestStat *out) {
    char path[1024];
    int e=translate(guest,path,sizeof(path));
    if (e) return -e;
    if (save_path(guest)) current_copy(path,sizeof(path),0);
    if (!out) return -EFAULT;
#ifdef _WIN32
    struct _stat64 s;
    int r=_stat64(path,&s) ? -errno : 0;
#else
    struct stat s;
    int r=stat(path,&s) ? -errno : 0;
    if (r==-ENOENT && !save_path(guest) && fix_case(path)) r=stat(path,&s) ? -errno : 0;
#endif
    if (save_trace() && save_path(guest)) printf("Save trace: stat(%s) -> %d, %lld bytes\n",guest,r,r ? -1LL : (long long)s.st_size);
    if (r) return r;
    convert_stat(&s,out); return 0;
}
static int64_t do_getdents(int fd,char *buffer,uint64_t size,int64_t *basep) {
    pthread_mutex_lock(&lock);
    File *f=get(fd);
    int64_t result=0;
    if (!f) result=-EBADF;
    else if (!f->dir) result=-EINVAL;
    else if (!buffer) result=-EFAULT;
    else if (size<512) result=-EINVAL;
    else {
        if (basep) *basep=(int64_t)f->position;
        uint64_t written=0;
        while (f->position<f->dir->count) {
            const char *name=f->dir->names+f->dir->offsets[f->position];
            size_t n=strlen(name); if (n>255) n=255;
            uint16_t reclen=(uint16_t)((8+n+1+7)&~(size_t)7);
            if (written+reclen>size) break;
            char *p=buffer+written;
            memset(p,0,reclen);
            uint32_t ino=(uint32_t)f->position+1;
            memcpy(p,&ino,4); memcpy(p+4,&reclen,2);
            p[6]=(char)f->dir->types[f->position]; p[7]=(char)n;
            memcpy(p+8,name,n);
            written+=reclen; ++f->position;
        }
        result=(int64_t)written;
    }
    pthread_mutex_unlock(&lock);
    return result;
}
static int64_t path_op(const char *guest,int op,int mode) {
#ifdef _WIN32
    (void)mode;
#endif
    if (game_path(guest)) return -EROFS;
    char path[1024];
    int e=translate(guest,path,sizeof(path));
    if (e) return -e;
    int r= op==0 ? mkdir(path,mode ? mode : 0755) : op==1 ? rmdir(path) : unlink(path);
    if (save_path(guest)) save_changed();
    r=r ? -errno : 0;
    if (save_trace() && save_path(guest)) printf("Save trace: %s(%s) -> %d\n",op==0 ? "mkdir" : op==1 ? "rmdir" : "unlink",guest,r);
    return r;
}
static int64_t do_rename(const char *from,const char *to) {
    if (game_path(from) || game_path(to)) return -EROFS;
    char a[1024],b[1024];
    int e=translate(from,a,sizeof(a));
    if (!e) e=translate(to,b,sizeof(b));
    if (e) return -e;
    uint64_t t0=host_monotonic_ns();
    int r=rename(a,b) ? -errno : 0;
    if (save_path(from) || save_path(to)) slow_io_note("rename",a,t0,host_monotonic_ns());
    if (save_path(from) || save_path(to)) save_changed();
    if (save_trace() && (save_path(from) || save_path(to))) printf("Save trace: rename(%s, %s) -> %d\n",from,to,r);
    return r;
}
static int64_t do_ftruncate(int fd,int64_t length) {
    if (fd>=0 && fd<3) return -EINVAL; /* never truncate the log the harness redirected us into */
    int h=host_fd_written(fd);
    if (h<0) return -EBADF;
#ifdef _WIN32
    return _chsize_s(h,length) ? -errno : 0;
#else
    return ftruncate(h,length) ? -errno : 0;
#endif
}
static int64_t do_truncate(const char *guest,int64_t length) {
    if (game_path(guest)) return -EROFS;
    char path[1024];
    int e=translate(guest,path,sizeof(path));
    if (e) return -e;
    if (save_path(guest)) { current_copy(path,sizeof(path),1); save_changed(); }
    if (save_trace() && save_path(guest)) printf("Save trace: truncate(%s, %lld)\n",guest,(long long)length);
#ifdef _WIN32
    int h = open(path, O_RDWR | O_BINARY);
    if (h < 0) return -errno;
    int r = _chsize_s(h, length);
    close(h);
    return r ? -errno : 0;
#else
    return truncate(path,length) ? -errno : 0;
#endif
}
static int64_t do_fsync(int fd) { int h=host_fd(fd); if (h<0) return -EBADF; return fsync(h) ? -errno : 0; }
static int64_t do_access(const char *guest,int mode) {
    char path[1024];
    int e=translate(guest,path,sizeof(path));
    if (e) return -e;
    if (save_path(guest)) current_copy(path,sizeof(path),0);
    int r=access(path,mode&7) ? -errno : 0;
    if (r==-ENOENT && !save_path(guest) && fix_case(path)) r=access(path,mode&7) ? -errno : 0;
    return r;
}

/* Convention adapters: sceKernel* -> Orbis error codes, POSIX -> -1 + errno. */
static int64_t sce(int64_t r) { return r<0 ? ERR(runtime_guest_errno((int)-r)) : r; }
static int64_t posix(int64_t r) { if (r<0) { *runtime_errno()=runtime_guest_errno((int)-r); return -1; } return r; }
#define PAIR(name,params,args) \
    static ABI int64_t sce_##name params { return sce(do_##name args); } \
    static ABI int64_t posix_##name params { return posix(do_##name args); }
PAIR(open,(const char *p,int f,int m),(p,f,m))
PAIR(close,(int fd),(fd))
PAIR(read,(int fd,void *b,uint64_t n),(fd,b,n))
PAIR(pread,(int fd,void *b,uint64_t n,int64_t o),(fd,b,n,o))
PAIR(write,(int fd,const void *b,uint64_t n),(fd,b,n))
PAIR(pwrite,(int fd,const void *b,uint64_t n,int64_t o),(fd,b,n,o))
PAIR(lseek,(int fd,int64_t o,int w),(fd,o,w))
PAIR(fstat,(int fd,GuestStat *s),(fd,s))
PAIR(stat,(const char *p,GuestStat *s),(p,s))
PAIR(getdents,(int fd,char *b,uint64_t n,int64_t *base),(fd,b,n,base))
PAIR(rename,(const char *a,const char *b),(a,b))
PAIR(ftruncate,(int fd,int64_t l),(fd,l))
PAIR(truncate,(const char *p,int64_t l),(p,l))
PAIR(fsync,(int fd),(fd))
static ABI int64_t posix_access(const char *p,int m) { return posix(do_access(p,m)); }
static ABI int64_t sce_mkdir(const char *p,int m) { return sce(path_op(p,0,m)); }
static ABI int64_t posix_mkdir(const char *p,int m) { return posix(path_op(p,0,m)); }
static ABI int64_t sce_rmdir(const char *p) { return sce(path_op(p,1,0)); }
static ABI int64_t posix_rmdir(const char *p) { return posix(path_op(p,1,0)); }
static ABI int64_t sce_unlink(const char *p) { return sce(path_op(p,2,0)); }
static ABI int64_t posix_unlink(const char *p) { return posix(path_op(p,2,0)); }
static ABI int32_t sce_check_reachability(const char *p) {
    GuestStat s; return (int32_t)sce(do_stat(p,&s));
}

static const RuntimeExport exports[]={
    {"sceKernelOpen",sce_open}, {"open",posix_open}, {"_open",posix_open},
    {"sceKernelClose",sce_close}, {"close",posix_close}, {"_close",posix_close},
    {"sceKernelRead",sce_read}, {"read",posix_read}, {"_read",posix_read},
    {"sceKernelPread",sce_pread}, {"pread",posix_pread},
    {"sceKernelWrite",sce_write}, {"write",posix_write}, {"_write",posix_write},
    {"sceKernelPwrite",sce_pwrite}, {"pwrite",posix_pwrite},
    {"sceKernelLseek",sce_lseek}, {"lseek",posix_lseek},
    {"sceKernelFstat",sce_fstat}, {"fstat",posix_fstat},
    {"sceKernelStat",sce_stat}, {"stat",posix_stat},
    {"sceKernelGetdirentries",sce_getdents}, {"getdirentries",posix_getdents},
    {"sceKernelRename",sce_rename}, {"rename",posix_rename},
    {"sceKernelFtruncate",sce_ftruncate}, {"ftruncate",posix_ftruncate},
    {"sceKernelTruncate",sce_truncate}, {"truncate",posix_truncate},
    {"sceKernelFsync",sce_fsync}, {"fsync",posix_fsync},
    {"access",posix_access}, {"sceKernelCheckReachability",sce_check_reachability},
    {"sceKernelMkdir",sce_mkdir}, {"mkdir",posix_mkdir},
    {"sceKernelRmdir",sce_rmdir}, {"rmdir",posix_rmdir},
    {"sceKernelUnlink",sce_unlink}, {"unlink",posix_unlink},
};
uintptr_t runtime_file_resolve(const char *name) { return RUNTIME_LOOKUP(exports,name); }
/* Host-side helpers for other modules (e.g. SaveData, Fios). */
int64_t runtime_file_open(const char *p,int f,int m) { return do_open(p,f,m); }
int64_t runtime_file_close(int fd) { return do_close(fd); }
int64_t runtime_file_read(int fd,void *b,uint64_t n) { return do_read(fd,b,n); }
int64_t runtime_file_pread(int fd,void *b,uint64_t n,int64_t o) { return do_pread(fd,b,n,o); }
int64_t runtime_file_write(int fd,const void *b,uint64_t n) { return do_write(fd,b,n); }
int64_t runtime_file_lseek(int fd,int64_t o,int w) { return do_lseek(fd,o,w); }
int64_t runtime_file_stat(const char *p,void *s) { return do_stat(p,s); }
int64_t runtime_file_fstat(int fd,void *s) { return do_fstat(fd,s); }
int64_t runtime_file_getdents(int fd,char *b,uint64_t n,int64_t *base) { return do_getdents(fd,b,n,base); }
int runtime_file_translate(const char *guest,char *out,size_t size) { return translate(guest,out,size); }
/* Counters for the load trace (BB_LOAD_TRACE): opens, reads, bytes read, wall time inside the host reads. */
void runtime_file_io_stats(uint64_t *opens_,uint64_t *reads_,uint64_t *bytes_,uint64_t *read_ns_) {
    if (opens_) *opens_=__atomic_load_n(&opens,__ATOMIC_RELAXED);
    if (reads_) *reads_=__atomic_load_n(&reads,__ATOMIC_RELAXED);
    if (bytes_) *bytes_=__atomic_load_n(&bytes_read,__ATOMIC_RELAXED);
    if (read_ns_) *read_ns_=__atomic_load_n(&read_ns,__ATOMIC_RELAXED);
}
/* The newest opens, newest first: up to `max` (at most OPEN_RING) paths of 120 bytes with their age in ms. */
size_t runtime_file_recent_opens(char (*paths)[120],uint64_t *age_ms,size_t max) {
    uint64_t now=host_monotonic_ns();
    pthread_mutex_lock(&lock);
    size_t have=open_ring_next<OPEN_RING ? open_ring_next : OPEN_RING, n=have<max ? have : max;
    for (size_t i=0;i<n;++i) {
        unsigned at=(open_ring_next-1-(unsigned)i)%OPEN_RING;
        memcpy(paths[i],open_ring[at].path,sizeof(open_ring[0].path));
        age_ms[i]=now>=open_ring[at].ns ? (now-open_ring[at].ns)/1000000u : 0;
    }
    pthread_mutex_unlock(&lock);
    return n;
}
void runtime_file_report(void) {
    printf("Runtime: files opened=%zu, reads=%zu (%llu bytes), writes=%zu, not found=%zu\n",
           opens,reads,(unsigned long long)bytes_read,writes,missing);
}
