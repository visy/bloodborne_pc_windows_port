#define _GNU_SOURCE
#include <assert.h>
#include <unistd.h>
#include "test_portable.h"
#ifdef _WIN32
#define usleep(us) Sleep((us) / 1000)
#endif
#include "../src/runtime_pad.c"

static int capture;
int bbgpu_overlay_captures_input(void) { return capture; }
int bbgpu_text_input_is_active(void) { return 0; }
static int ping_on, pings;
int bbgpu_ping_combo_enabled(void) { return ping_on; }
void bbgpu_ping_request(void) { ++pings; }
static int gather_on, gathers;
int bbgpu_gather_combo_enabled(void) { return gather_on; }
void bbgpu_gather_request(const char *source) { (void)source; ++gathers; }
static int chat_on, chats;
int bbgpu_chat_enabled(void) { return chat_on; }
void bbgpu_chat_request_pad(const char *source) { (void)source; ++chats; }
int bbgpu_text_input_test_queue(const char *keys) { (void)keys; return 1; }
void bbgpu_reflex_pre_input_sample(void) {}
void bbgpu_reflex_on_input_sampled(void) {}
void bbgpu_latency_pad_read(void) {}
int bbgpu_pad_fresh(void) { return 0; }
/* Mouse & keyboard mode (after Mrsuss60/bloodborne_pc_windows_port's test stubs). */
static int mk_mode;
static float mk_dx;
static uint32_t mk_buttons;
static int mk_wheel_down;
static int bind_generation; /* the in-game menu rewrote key lines (BbMouseState.bindings_generation) */
int bbgpu_mouse_keyboard(BbMouseState *state, int consume_motion) {
    memset(state,0,sizeof(*state));
    state->bindings_generation=bind_generation;
    state->dx=mk_dx; state->buttons=mk_buttons;
    state->sens_x=state->sens_y=1.0f; state->deadzone=0.05f; state->smoothing=0.0f;
    state->wheel=1;
    if (consume_motion) { mk_dx=0.0f; state->wheel_down=mk_wheel_down; mk_wheel_down=0; }
    return mk_mode;
}
int bbgpu_test_key(const char *name) { (void)name; return 1; }
static int prompt_style_setting; /* bbport.ini prompt_style (PROMPT_STYLE_*) */
int bbgpu_prompt_style(void) { return prompt_style_setting; }
static int key_ramp_setting; /* keyboard movement ramp (bbport.ini key_ramp) */
int bbgpu_key_ramp(void) { return key_ramp_setting; }

/* Button prompts (src/pad_prompts.h): the pad type's set, the prompt_style override, SDL's letters
 * (Nintendo: the bottom button is B), short key names. */
static void test_prompt_logic(void) {
    char l[32];
    assert(prompt_set_for_type(SDL_GAMEPAD_TYPE_PS4)==PROMPT_SET_PLAYSTATION &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_PS5)==PROMPT_SET_PLAYSTATION &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_PS3)==PROMPT_SET_PLAYSTATION);
    assert(prompt_set_for_type(SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_PRO)==PROMPT_SET_NINTENDO &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_PAIR)==PROMPT_SET_NINTENDO &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_LEFT)==PROMPT_SET_NINTENDO &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_GAMECUBE)==PROMPT_SET_NINTENDO);
    assert(prompt_set_for_type(SDL_GAMEPAD_TYPE_XBOXONE)==PROMPT_SET_XBOX &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_XBOX360)==PROMPT_SET_XBOX &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_STANDARD)==PROMPT_SET_XBOX &&
           prompt_set_for_type(SDL_GAMEPAD_TYPE_UNKNOWN)==PROMPT_SET_XBOX);
    /* Auto: the last device; an override names the pad's set, Keyboard wins always. */
    assert(prompt_set_choose(PROMPT_STYLE_AUTO,1,SDL_GAMEPAD_TYPE_PS5)==PROMPT_SET_KEYBOARD);
    assert(prompt_set_choose(PROMPT_STYLE_AUTO,0,SDL_GAMEPAD_TYPE_PS5)==PROMPT_SET_PLAYSTATION);
    assert(prompt_set_choose(PROMPT_STYLE_AUTO,0,SDL_GAMEPAD_TYPE_XBOX360)==PROMPT_SET_XBOX);
    assert(prompt_set_choose(PROMPT_STYLE_NINTENDO,0,SDL_GAMEPAD_TYPE_XBOX360)==PROMPT_SET_NINTENDO);
    assert(prompt_set_choose(PROMPT_STYLE_NINTENDO,1,SDL_GAMEPAD_TYPE_XBOX360)==PROMPT_SET_KEYBOARD);
    assert(prompt_set_choose(PROMPT_STYLE_XBOX,0,SDL_GAMEPAD_TYPE_PS4)==PROMPT_SET_XBOX);
    assert(prompt_set_choose(PROMPT_STYLE_PLAYSTATION,0,SDL_GAMEPAD_TYPE_XBOXONE)==PROMPT_SET_PLAYSTATION);
    assert(prompt_set_choose(PROMPT_STYLE_KEYBOARD,0,SDL_GAMEPAD_TYPE_XBOXONE)==PROMPT_SET_KEYBOARD);
    /* Letters by SDL's labels for the set's pad type: Nintendo swaps them, the function stays. */
    static const struct { int set; SDL_GamepadType type; int button; const char *label; } letters[]={
        {PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_XBOXONE,SDL_GAMEPAD_BUTTON_SOUTH,"A"},
        {PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_XBOXONE,SDL_GAMEPAD_BUTTON_EAST,"B"},
        {PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_XBOXONE,SDL_GAMEPAD_BUTTON_WEST,"X"},
        {PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_XBOXONE,SDL_GAMEPAD_BUTTON_NORTH,"Y"},
        /* the 8BitDo case: an Xbox 360 type pad with Nintendo letters chosen */
        {PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_SOUTH,"B"},
        {PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_EAST,"A"},
        {PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_WEST,"Y"},
        {PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_NORTH,"X"},
        {PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_PRO,SDL_GAMEPAD_BUTTON_SOUTH,"B"},
        /* Xbox chosen for a Switch pad: Xbox letters */
        {PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_PRO,SDL_GAMEPAD_BUTTON_SOUTH,"A"},
        {PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_PS4,SDL_GAMEPAD_BUTTON_NORTH,"Y"},
    };
    for (size_t i=0;i<sizeof(letters)/sizeof(*letters);++i) {
        assert(prompt_pad_label(letters[i].set,letters[i].type,letters[i].button,l,sizeof l)=='F');
        if (strcmp(l,letters[i].label)) { printf("letter %zu: %s, not %s\n",i,l,letters[i].label); assert(0); }
    }
    assert(prompt_pad_label(PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_LEFT_SHOULDER,l,sizeof l)=='S' && !strcmp(l,"L"));
    assert(prompt_pad_label(PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,PROMPT_PAD_RIGHT_TRIGGER,l,sizeof l)=='S' && !strcmp(l,"ZR"));
    assert(prompt_pad_label(PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_START,l,sizeof l)=='C' && !strcmp(l,"+"));
    assert(prompt_pad_label(PROMPT_SET_NINTENDO,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_BACK,l,sizeof l)=='C' && !strcmp(l,"-"));
    assert(prompt_pad_label(PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_XBOX360,PROMPT_PAD_LEFT_TRIGGER,l,sizeof l)=='S' && !strcmp(l,"LT"));
    assert(prompt_pad_label(PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_START,l,sizeof l)=='C' && !strcmp(l,"Menu"));
    assert(prompt_pad_label(PROMPT_SET_XBOX,SDL_GAMEPAD_TYPE_XBOX360,SDL_GAMEPAD_BUTTON_DPAD_UP,l,sizeof l)==0); /* the game's d-pad */
    assert(prompt_pad_label(PROMPT_SET_PLAYSTATION,SDL_GAMEPAD_TYPE_PS4,SDL_GAMEPAD_BUTTON_SOUTH,l,sizeof l)==0);
    /* Key caps: short names, arrows. */
    static const struct { const char *sdl, *cap; } keys[]={
        {"Escape","Esc"}, {"Backspace","Bksp"}, {"Return","\xe2\x86\xb5"}, {"Left Shift","\xe2\x87\xa7"},
        {"Up","\xe2\x86\x91"}, {"Left","\xe2\x86\x90"}, {"Keypad 5","Num5"}, {"Space","\xe2\x90\xa3"},
        {"PageDown","PgDn"}, {"E","E"}, {"",""},
    };
    for (size_t i=0;i<sizeof(keys)/sizeof(*keys);++i) {
        prompt_key_label(keys[i].sdl,l,sizeof l);
        assert(!strcmp(l,*keys[i].sdl ? keys[i].cap : "?"));
    }
}
#ifdef _WIN32
uint64_t host_monotonic_ns(void) {
    LARGE_INTEGER f, c;
    QueryPerformanceFrequency(&f); QueryPerformanceCounter(&c);
    return (uint64_t)((double)c.QuadPart * 1e9 / (double)f.QuadPart);
}
#endif
uintptr_t runtime_lookup(const RuntimeExport *table, size_t count, const char *name) {
    (void)table; (void)count; (void)name;
    return 0;
}

static void inject(const char *path, const char *tokens) {
    FILE *f=fopen(path,"w");
    assert(f);
    fputs(tokens,f);
    fclose(f);
    usleep(25000);
}

/* Keyboard sticks (after Supermedo/bloodborne_pc a147eb8, 576514c, 4b930b10): last-wins opposite
 * keys, a square gate (the larger axis all the way: a run at every angle), turns in steps of at
 * most 30 degrees and a released direction held 60 ms (cassioKenji's measurements, PR #74 there).
 * Classic layout: W/A/S/D move. */
static double stick_deg(int x, int y) { return atan2((double)y,(double)x)*180.0/3.14159265358979323846; }
static void test_keyboard_sticks(void) {
    static bool k[SDL_SCANCODE_COUNT];
    PadData d;
    memset(&key_move_stick,0,sizeof(key_move_stick));
    memset(&d,0,sizeof(d)); d.left_x=d.left_y=d.right_x=d.right_y=128;
    k[SDL_SCANCODE_A]=true; apply_keyboard(&d,k); assert(d.left_x==0 && d.left_y==128);
    k[SDL_SCANCODE_D]=true; apply_keyboard(&d,k);
    assert(d.left_x!=128 || d.left_y!=128); /* D pressed last: never a neutral stick on the way */
    k[SDL_SCANCODE_A]=k[SDL_SCANCODE_D]=false;
    memset(&key_move_stick,0,sizeof(key_move_stick));
    memset(&d,0,sizeof(d)); d.left_x=d.left_y=d.right_x=d.right_y=128;
    k[SDL_SCANCODE_W]=k[SDL_SCANCODE_D]=true; apply_keyboard(&d,k);
    assert(d.left_x==255 && d.left_y==0); /* the square's corner: the larger axis all the way */
    k[SDL_SCANCODE_W]=k[SDL_SCANCODE_D]=false;
    memset(&key_move_stick,0,sizeof(key_move_stick));

    /* Timed: a 60 Hz read; A then D turns through forward, at most 30 degrees a read, the larger
     * axis always 127, and arrives. */
    KeyStickState s; memset(&s,0,sizeof(s));
    uint64_t t=1000000; int x, y, reads=0;
    assert(key_stick_step(&s,-1,0,t,&x,&y) && x==-127 && y==0);
    double prev=stick_deg(x,y);
    do {
        t+=16667;
        assert(key_stick_step(&s,1,0,t,&x,&y));
        const double now=stick_deg(x,y);
        double turn=fabs(fmod(now-prev+540.0,360.0)-180.0);
        assert(turn<=30.5);
        assert((abs(x)==127 || abs(y)==127));
        if (y) assert(y<0); /* the half turn goes through forward (W), not back */
        prev=now; ++reads;
    } while ((x!=127 || y!=0) && reads<40);
    assert(x==127 && y==0 && reads>=6 && reads<=20);
    /* A long gap between reads still turns at most 30 degrees. */
    t+=200000;
    assert(key_stick_step(&s,0,-1,t,&x,&y));
    assert(fabs(fmod(stick_deg(x,y)+540.0,360.0)-180.0)<=30.5+0.0); /* from 0 deg by 30 */
    /* Released: the last direction is held 60 ms, then neutral. */
    int hx=x, hy=y;
    assert(key_stick_step(&s,0,0,t+=1000,&x,&y) && x==hx && y==hy);
    assert(key_stick_step(&s,0,0,t+=40000,&x,&y) && x==hx && y==hy);
    assert(!key_stick_step(&s,0,0,t+=30000,&x,&y));
    /* Pressed again after neutral: the new direction at once. */
    assert(key_stick_step(&s,0,1,t+=16667,&x,&y) && x==0 && y==127);
    /* A sideways half turn (W <-> S ... here S -> W) goes through the right. */
    t+=16667; assert(key_stick_step(&s,0,-1,t,&x,&y) && x>0);
}

/* The walk key (after Mrsuss60/bloodborne_pc_windows_port 5e029181 by HatsyRei): Left Alt in both
 * layouts keeps the keyboard's move stick at KEY_STICK_WALK on its larger axis, same angle, sets
 * no button, leaves the right stick and a gamepad's stick alone, and alone moves nothing. */
static void test_walk_key(void) {
    static bool k[SDL_SCANCODE_COUNT];
    PadData d;
    for (int mk=0;mk<2;++mk) {
        load_bindings(mk);
        assert(bindings[IN_WALK].key_count==1 && bindings[IN_WALK].keys[0]==SDL_SCANCODE_LALT);
        assert(input_buttons[IN_WALK]==0 && !strcmp(input_names[IN_WALK],"walk"));
        memset(&key_move_stick,0,sizeof(key_move_stick));
        memset(k,0,sizeof(k));
        memset(&d,0,sizeof(d)); d.left_x=d.left_y=d.right_x=d.right_y=128;
        k[SDL_SCANCODE_LALT]=true; apply_keyboard(&d,k); /* Alt alone: neutral */
        assert(d.buttons==0 && d.left_x==128 && d.left_y==128 && d.right_x==128 && d.right_y==128);
        k[SDL_SCANCODE_W]=true; apply_keyboard(&d,k);
        assert(d.buttons==0 && d.left_x==128 && d.left_y==128-KEY_STICK_WALK);
        assert(KEY_STICK_WALK>47 && KEY_STICK_WALK<100); /* past the dead zone (40 stands), under a run (127) */
        k[SDL_SCANCODE_W]=false;
        memset(&key_move_stick,0,sizeof(key_move_stick));
        k[SDL_SCANCODE_S]=k[SDL_SCANCODE_D]=true; d.left_x=d.left_y=128; apply_keyboard(&d,k);
        assert(d.left_x==128+KEY_STICK_WALK && d.left_y==128+KEY_STICK_WALK); /* the corner */
        k[SDL_SCANCODE_LALT]=false; apply_keyboard(&d,k); /* let go: a run again */
        assert(d.left_x==255 && d.left_y==255);
        k[SDL_SCANCODE_S]=k[SDL_SCANCODE_D]=false;
        memset(&key_move_stick,0,sizeof(key_move_stick));
        /* No move key: a gamepad's stick passes through under a held walk key. */
        k[SDL_SCANCODE_LALT]=true; d.left_x=200; d.left_y=30; apply_keyboard(&d,k);
        assert(d.left_x==200 && d.left_y==30 && d.buttons==0);
        k[SDL_SCANCODE_LALT]=false;
    }
    load_bindings(0);
}

/* The keyboard stick's analog ramp (after Mrsuss60/bloodborne_pc_windows_port 94388d59): the size
 * rises over 70 ms, falls over 45 ms, keeps the direction (and the square gate) of
 * key_stick_step, an idle start begins at the first sample, and the gamepad's own stick is never
 * replaced while no key is down (the drift Mrsuss60 fixed: a resting gamepad's offset must not
 * leak into keyboard movement, and keys drive both axes). */
static void test_key_ramp(void) {
    KeyRampState r; memset(&r,0,sizeof(r));
    uint64_t t=5000000; int x=0, y=0;
    /* W held from t: the first sample starts the ramp (no stick yet), then 16.7 ms steps. */
    assert(!key_ramp_step(&r,1,0,-127,t,&x,&y));
    int last=0;
    for (int i=1;i<=4;++i) {
        t+=16667;
        const int on=key_ramp_step(&r,1,0,-127,t,&x,&y);
        assert(on && x==0 && y<=0);
        assert(-y>=last); /* rising only */
        last=-y;
    }
    /* 66.7 ms in: 95% of 70 ms, not yet all the way; one more read arrives. */
    assert(last>=110 && last<127);
    t+=16667; assert(key_ramp_step(&r,1,0,-127,t,&x,&y) && y==-127 && x==0);
    /* Diagonal (the square's corner): both axes ramp together, the same share; no unit-circle round. */
    KeyRampState c; memset(&c,0,sizeof(c));
    t=9000000; key_ramp_step(&c,1,127,-127,t,&x,&y);
    t+=35000; assert(key_ramp_step(&c,1,127,-127,t,&x,&y) && x==64 && y==-64);
    t+=35000; assert(key_ramp_step(&c,1,127,-127,t,&x,&y) && x==127 && y==-127);
    /* Released: the held direction falls to 0 in 45 ms (and the stick is then gone), same direction. */
    t+=22500; assert(key_ramp_step(&c,0,0,0,t,&x,&y) && x==64 && y==-64);
    t+=22500; assert(!key_ramp_step(&c,0,0,0,t,&x,&y));
    /* Pressed again after idle: starts from nothing, not from a stale clock (no jump to 71%). */
    t+=2000000; assert(!key_ramp_step(&c,1,-127,0,t,&x,&y));
    t+=16667; assert(key_ramp_step(&c,1,-127,0,t,&x,&y) && x<0 && x>-50);
    /* A direction change while the stick is up keeps its size (key_stick_step turns the angle). */
    t+=16667; key_ramp_step(&c,1,-127,0,t,&x,&y); const int before=x;
    t+=16667; assert(key_ramp_step(&c,1,0,127,t,&x,&y) && x==0 && y>0 && y>=-before);
    /* A frozen game (huge gap) counts for 50 ms at most: the full rise is 70 ms. */
    KeyRampState g; memset(&g,0,sizeof(g));
    key_ramp_step(&g,1,0,127,1000,&x,&y);
    assert(key_ramp_step(&g,1,0,127,1000+10000000,&x,&y) && y>80 && y<127);

    /* Through apply_keyboard with key_ramp on: W eases in from neutral and out again; off = jumps. */
    static bool k[SDL_SCANCODE_COUNT];
    PadData d;
    load_bindings(0);
    memset(&key_move_stick,0,sizeof(key_move_stick));
    memset(&key_move_ramp,0,sizeof(key_move_ramp));
    key_ramp_setting=1;
    memset(&d,0,sizeof(d)); d.left_x=d.left_y=d.right_x=d.right_y=128;
    k[SDL_SCANCODE_W]=true; apply_keyboard(&d,k);
    assert(d.left_x==128 && d.left_y==128); /* the first read: nothing yet */
    usleep(25000); d.left_x=d.left_y=128; apply_keyboard(&d,k);
    assert(d.left_x==128 && d.left_y<128 && d.left_y>0); /* on the way up, x centered: no sideways drift */
    usleep(120000); d.left_x=d.left_y=128; apply_keyboard(&d,k);
    assert(d.left_x==128 && d.left_y==0);
    /* A gamepad's drift (x offset 140) does not leak: both axes belong to the keys. */
    d.left_x=140; d.left_y=128; apply_keyboard(&d,k);
    assert(d.left_x==128 && d.left_y==0);
    k[SDL_SCANCODE_W]=false;
    apply_keyboard(&d,k); /* the release starts key_stick_step's 60 ms hold */
    usleep(300000); d.left_x=200; d.left_y=30; apply_keyboard(&d,k); /* long idle: pad passes through */
    assert(d.left_x==200 && d.left_y==30);
    /* A <-> D with the ramp on (Mrsuss60 8ea9aa37): the newer key takes over at once and the half
     * turn runs through the centre along the new axis: no sweep through forward, y stays centred. */
    memset(&key_move_stick,0,sizeof(key_move_stick)); memset(&key_move_ramp,0,sizeof(key_move_ramp));
    k[SDL_SCANCODE_A]=true; apply_keyboard(&d,k); usleep(50000); d.left_x=d.left_y=128; apply_keyboard(&d,k);
    usleep(50000); d.left_x=d.left_y=128; apply_keyboard(&d,k);
    assert(d.left_x==0 && d.left_y==128);
    k[SDL_SCANCODE_D]=true; d.left_x=d.left_y=128; apply_keyboard(&d,k); /* D pressed while A is held */
    assert(d.left_y==128 && d.left_x>=128); /* centre, then right: never left, never forward */
    for (int i=0;i<6;++i) { usleep(20000); d.left_x=d.left_y=128; apply_keyboard(&d,k); assert(d.left_y==128 && d.left_x>=128); }
    assert(d.left_x>128);
    k[SDL_SCANCODE_D]=false; d.left_x=d.left_y=128; apply_keyboard(&d,k); /* D up, A still down: A again */
    usleep(30000); d.left_x=d.left_y=128; apply_keyboard(&d,k);
    assert(d.left_x<128 && d.left_y==128);
    k[SDL_SCANCODE_A]=false;
    key_ramp_setting=0;
    memset(&key_move_stick,0,sizeof(key_move_stick));
    k[SDL_SCANCODE_W]=true; d.left_x=d.left_y=128; apply_keyboard(&d,k);
    assert(d.left_y==0); /* off: the old instant stick */
    k[SDL_SCANCODE_W]=false;
    memset(&key_move_stick,0,sizeof(key_move_stick));
}

/* Xbox pads: Back + d-pad left/right clicks the touchpad halves (after Supermedo/bloodborne_pc
 * a04e1e95, parsifal295's PR #39); Back alone clicks the left half for 150 ms on release. */
static int combo_yes(void) { return 1; }
static int combo_no(void) { return 0; }
/* Back + R3 (ping) / Back + L3 (I5 gather) on pads without a touch surface. */
static void test_back_click_combo(void) {
    BackClickCombo c={0,0};
    uint32_t b=BTN_L3;
    assert(!back_click_combo(&c,0,&b,BTN_L3,combo_yes) && b==BTN_L3);  /* L3 alone: the game's */
    b=0;
    assert(!back_click_combo(&c,1,&b,BTN_L3,combo_yes));              /* Back down */
    b=BTN_L3|BTN_CROSS;
    assert(back_click_combo(&c,1,&b,BTN_L3,combo_yes) && b==BTN_CROSS); /* Back + L3: fires, L3 kept */
    b=BTN_L3;
    assert(!back_click_combo(&c,1,&b,BTN_L3,combo_yes) && b==0);       /* held: once, still kept */
    b=BTN_L3;
    assert(!back_click_combo(&c,0,&b,BTN_L3,combo_yes) && b==0);       /* Back up first: kept until released */
    b=0;
    assert(!back_click_combo(&c,0,&b,BTN_L3,combo_yes));
    b=BTN_L3;
    assert(!back_click_combo(&c,0,&b,BTN_L3,combo_yes) && b==BTN_L3);  /* then the game's again */
    BackClickCombo guest={0,0};
    b=BTN_L3;
    assert(!back_click_combo(&guest,1,&b,BTN_L3,combo_no) && b==BTN_L3); /* not the host: the game's */
    BackClickCombo early={0,0};
    b=BTN_L3;
    assert(!back_click_combo(&early,0,&b,BTN_L3,combo_yes));
    assert(!back_click_combo(&early,1,&b,BTN_L3,combo_yes) && b==BTN_L3); /* L3 held before Back: no combo */
}
static void test_back_combo(void) {
    uint64_t t=1000000;
    assert(back_combo_step(0,0,0,0,t)==-1);
    assert(back_combo_step(1,0,0,0,t+=10000)==-1);       /* Back held alone: nothing yet */
    assert(back_combo_step(0,0,0,0,t+=10000)==0);        /* released: a left-half click */
    assert(back_combo_step(0,0,0,0,t+=100000)==0);       /* ... for 150 ms */
    assert(back_combo_step(0,0,0,0,t+=60000)==-1);
    assert(back_combo_step(1,0,0,0,t+=10000)==-1);
    assert(back_combo_step(1,0,1,0,t+=10000)==1);        /* Back + right: the right half */
    assert(back_combo_step(1,0,1,0,t+=10000)==1);        /* while the d-pad is held */
    assert(back_combo_step(1,0,0,0,t+=10000)==-1);
    assert(back_combo_step(0,0,0,0,t+=10000)==-1);       /* no left click after a combo */
    assert(back_combo_step(1,1,0,0,t+=10000)==0);        /* Back + left: the left half */
    assert(back_combo_step(0,0,0,0,t+=10000)==-1);
    assert(back_combo_step(1,0,0,1,t+=10000)==-1);     /* Back + R3: a ping (I2) */
    assert(back_combo_step(0,0,0,0,t+=10000)==-1);     /* no gestures click after it */
    /* The masking: Back reads released, and while it is held, d-pad left/right too. Without a
     * gamepad pad_value reads nothing, so only the binding rule is checked here. */
    assert(back_combo_wanted(NULL)==0);
}

int main(void) {
    char path[512];
    load_bindings(0);
    test_keyboard_sticks();
    test_walk_key();
    test_key_ramp();
    test_back_combo();
    test_back_click_combo();
    const int created=bb_test_temp_file(path,sizeof(path),"bbport-pad-test-");
    assert(created==0);
    bb_test_setenv("BB_PAD_FILE",path);
    /* bbport.ini controls: buttons moved, a trigger as a button and a button as a trigger. */
    char config[512];
    const int config_created=bb_test_temp_file(config,sizeof(config),"bbport-pad-config-");
    assert(config_created==0);
    const char controls[]="upscaler=fsr3\npad.cross=b\npad.circle=a\npad.r2=rightshoulder\n"
                          "pad.r1=righttrigger\nkey.cross=X, Space\npad.bogus=a\nmkkey.triangle=T\n"
                          "mkkey.square=R, Mouse X1\n";
    const int written=bb_test_write_file(config,controls,sizeof(controls)-1);
    assert(written==0);
    bb_test_setenv("BB_CONFIG",config);
    bb_test_setenv("SDL_VIDEODRIVER","dummy");
    /* Only the virtual test controller is a gamepad, whatever is plugged in. */
    SDL_SetHint(SDL_HINT_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT,"0x1d50/0x6189");
    assert(SDL_Init(SDL_INIT_VIDEO|SDL_INIT_GAMEPAD));
    assert(pad_init()==0 && pad_open(1,0,0,NULL)==1);
    PadData data;
    inject(path,"cross l3 touchpad_left");
    assert(pad_read_state(1,&data)==0);
    assert((data.buttons & (BTN_CROSS|BTN_L3|BTN_TOUCHPAD))==(BTN_CROSS|BTN_L3|BTN_TOUCHPAD));
    /* A new touch gets a new id (1..127), as from a DualShock 4: the game ignores id 0. */
    assert(data.touch_count==1 && data.touches[0].x==480 && data.touches[0].y==471 && data.touches[0].id==1);
    inject(path,"touchpad_right");
    assert(pad_read_state(1,&data)==0 && data.touch_count==1 && data.touches[0].x==1440);
    inject(path,"");
    assert(pad_read_state(1,&data)==0 && data.buttons==0 && data.touch_count==0);

    SDL_VirtualJoystickTouchpadDesc touch={.nfingers=2};
    SDL_VirtualJoystickDesc desc;
    SDL_INIT_INTERFACE(&desc);
    desc.type=SDL_JOYSTICK_TYPE_GAMEPAD;
    desc.naxes=SDL_GAMEPAD_AXIS_COUNT;
    desc.nbuttons=SDL_GAMEPAD_BUTTON_COUNT;
    desc.button_mask=(1u<<SDL_GAMEPAD_BUTTON_COUNT)-1;
    desc.axis_mask=(1u<<SDL_GAMEPAD_AXIS_COUNT)-1;
    desc.name="bbport test controller";
    desc.vendor_id=0x1d50;
    desc.product_id=0x6189;
    desc.ntouchpads=1;
    desc.touchpads=&touch;
    SDL_JoystickID id=SDL_AttachVirtualJoystick(&desc);
    assert(id!=0);
    SDL_Joystick *joystick=SDL_OpenJoystick(id);
    assert(joystick);
    assert(SDL_SetJoystickVirtualTouchpad(joystick,0,0,true,0.75f,0.5f,1.0f));
    assert(SDL_SetJoystickVirtualTouchpad(joystick,0,1,true,0.25f,1.0f,1.0f));
    assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_TOUCHPAD,true));
    SDL_UpdateJoysticks();
    SDL_UpdateGamepads();
    assert(pad_read_state(1,&data)==0);
    assert(gamepad && data.touch_count==2 && (data.buttons & BTN_TOUCHPAD));
    assert(data.touches[0].x==1439 && data.touches[0].y==471 && data.touches[0].id==2);
    assert(data.touches[1].x==480 && data.touches[1].y==942 && data.touches[1].id==3);
    capture=1;
    assert(pad_read_state(1,&data)==0 && data.touch_count==0 && data.buttons==0);
    capture=0;
    assert(SDL_SetJoystickVirtualTouchpad(joystick,0,0,false,0,0,0));
    assert(SDL_SetJoystickVirtualTouchpad(joystick,0,1,false,0,0,0));
    SDL_UpdateJoysticks();
    SDL_UpdateGamepads();
    assert(pad_read_state(1,&data)==0 && data.touch_count==1 && data.touches[0].x==480);
    assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_TOUCHPAD,false));
    /* The capture above holds the pad neutral until everything is released (hold_after_capture,
     * runtime_pad.c): the touchpad button was still down. Released now, input flows again. */
    SDL_UpdateJoysticks();
    SDL_UpdateGamepads();
    assert(pad_read_state(1,&data)==0 && data.buttons==0);
    assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_EAST,true));
    assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER,true));
    assert(SDL_SetJoystickVirtualAxis(joystick,SDL_GAMEPAD_AXIS_RIGHT_TRIGGER,32767));
    SDL_UpdateJoysticks();
    SDL_UpdateGamepads();
    assert(pad_read_state(1,&data)==0);
    assert(data.buttons==(BTN_CROSS|BTN_R2|BTN_R1) && data.r2==255);
    assert(bindings[IN_CROSS].key_count==2 && bindings[IN_CROSS].keys[0]==SDL_SCANCODE_X &&
           bindings[IN_CROSS].keys[1]==SDL_SCANCODE_SPACE);
    /* Mouse & keyboard mode: its own keys (mkkey.* lines, key.* ignored), the left button R1, the
     * mouse's speed on the right stick. The gamepad is released first (hold_after_capture). */
    assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_EAST,false));
    assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER,false));
    assert(SDL_SetJoystickVirtualAxis(joystick,SDL_GAMEPAD_AXIS_RIGHT_TRIGGER,-32768)); /* raw: released */
    SDL_UpdateJoysticks();
    SDL_UpdateGamepads();
    assert(pad_read_state(1,&data)==0 && data.buttons==0);
    mk_mode=1; mk_buttons=1;
    assert(pad_read_state(1,&data)==0);
    assert(bindings[IN_CROSS].keys[0]==SDL_SCANCODE_E && bindings[IN_TRIANGLE].key_count==1 &&
           bindings[IN_TRIANGLE].keys[0]==SDL_SCANCODE_T && bindings[IN_CIRCLE].keys[0]==SDL_SCANCODE_SPACE);
    assert(data.buttons==BTN_R1 && data.right_x==128);
    usleep(20000);
    mk_dx=100.0f; /* 5000 px/s: full deflection */
    assert(pad_read_state(1,&data)==0 && data.right_x==255);
    /* The measured camera curve (deadzone compensation, after 90008b39 by Mrsuss60): the
     * slowest motion past the mouse dead zone already turns (past the game's 46.7), the turn
     * grows with the motion, stays below the game's fast turn (from ~122) until full speed. */
    assert(look_deflection(0.0f)==0.0f && look_deflection(0.01f)>46.7f && look_deflection(0.01f)<48.0f);
    assert(look_deflection(0.5f)<look_deflection(0.6f) && look_deflection(0.999f)<=120.0f &&
           look_deflection(1.0f)==127.0f);
    {
        float ox=0.0f, oy=0.0f;
        look_stick(4.0f,0.0f,6.35f,&ox,&oy);     /* below the mouse dead zone */
        assert(ox==0.0f && oy==0.0f);
        look_stick(30.0f,-30.0f,6.35f,&ox,&oy);  /* round: the direction kept */
        assert(ox>33.0f && oy<-33.0f && fabsf(ox+oy)<0.01f);
    }
    /* Upstream 0.51 #52: mouse names in bindings; a bound side button leaves the built-in scheme
     * (X1 is Square here, not L1); the wheel a short d-pad press per notch; pad-file mouse tokens. */
    assert(key_from_name("Mouse Left")==MOUSE_KEY+SDL_BUTTON_LEFT && key_from_name("wheel down")==MOUSE_WHEEL_DOWN);
    assert(bindings[IN_SQUARE].key_count==2 && bindings[IN_SQUARE].keys[1]==MOUSE_KEY+SDL_BUTTON_X1);
    mk_buttons=8;
    usleep(5000);
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_SQUARE) && !(data.buttons & BTN_L1));
    mk_buttons=0;
    usleep(5000);
    mk_wheel_down=1;
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_DOWN));
    usleep(70000);
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_DOWN));
    usleep(70000);
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_DOWN));
    mouse_wheel_step(1000000,0,2);
    assert(wheel_phase[1]==1 && mouse_key_down(MOUSE_WHEEL_DOWN));
    mouse_wheel_step(1070000,0,0);
    assert(!mouse_key_down(MOUSE_WHEEL_DOWN));
    mouse_wheel_step(1140000,0,0);
    assert(mouse_key_down(MOUSE_WHEEL_DOWN) && wheel_pending[1]==0);
    mouse_wheel_reset();
    inject(path,"mouse_right mouse=3000,0");
    usleep(5000);
    assert(pad_read_state(1,&data)==0);
    usleep(10000);
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_L2) && data.l2==255 && data.right_x>200);
    inject(path,"");
    for (int i=0;i<30;++i) { usleep(5000); pad_read_state(1,&data); }
    assert(!(data.buttons & BTN_L2) && data.right_x==128);
    /* The in-game menu's key rows (90008b39 by Mrsuss60): new lines are read again as soon as
     * the generation changes, without a layout switch; a mouse button named there leaves the
     * built-in scheme (left now Cross, not R1). */
    const char rebound[]="upscaler=fsr3\nkey.cross=X, Space\nmkkey.triangle=Y\nmkkey.cross=Mouse Left\n";
    assert(bb_test_write_file(config,rebound,sizeof(rebound)-1)==0);
    assert(pad_read_state(1,&data)==0 && bindings[IN_TRIANGLE].keys[0]==SDL_SCANCODE_T);
    ++bind_generation;
    mk_buttons=1;
    assert(pad_read_state(1,&data)==0 && bindings[IN_TRIANGLE].keys[0]==SDL_SCANCODE_Y);
    assert((data.buttons & BTN_CROSS) && !(data.buttons & BTN_R1));
    mk_buttons=0;
    assert(bb_test_write_file(config,controls,sizeof(controls)-1)==0);
    ++bind_generation;
    assert(pad_read_state(1,&data)==0 && bindings[IN_TRIANGLE].keys[0]==SDL_SCANCODE_T);
    /* src/pad_bindings.h names: a binding line's name for each code. */
    assert(!strcmp(key_name(MOUSE_KEY+SDL_BUTTON_X2),"Mouse X2") && !strcmp(key_name(SDL_SCANCODE_Q),"Q") &&
           key_from_name(key_name(MOUSE_WHEEL_UP))==MOUSE_WHEEL_UP && !*key_name(0));
    assert(key_from_name("rshift")==SDL_SCANCODE_RSHIFT && key_from_name("enter")==SDL_SCANCODE_RETURN &&
           key_from_name("lshift")==SDL_SCANCODE_LSHIFT && key_from_name("esc")==SDL_SCANCODE_ESCAPE);
    mk_mode=0; mk_buttons=0;
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_R1) && data.right_x==128 &&
           bindings[IN_CROSS].keys[0]==SDL_SCANCODE_X);
    /* I2 pings: touchpad + R3 is a ping and reaches the game as neither; the touchpad alone is
     * held back while down and given to the game as a short click when released. */
    ping_on=1;
    inject(path,"touchpad");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_TOUCHPAD) && data.touch_count==0);
    inject(path,"touchpad r3");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & (BTN_TOUCHPAD|BTN_R3)) && data.touch_count==0 && pings==1);
    inject(path,"r3");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_R3) && pings==1); /* held back until released */
    inject(path,"");
    assert(pad_read_state(1,&data)==0 && data.buttons==0);
    inject(path,"r3");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_R3) && pings==1); /* R3 alone: the game's */
    inject(path,"touchpad r3");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_TOUCHPAD) && (data.buttons & BTN_R3) &&
           pings==1); /* R3 held before the touchpad: the game's lock-on, no ping */
    inject(path,"");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_TOUCHPAD) && data.touch_count==1 && pings==1);
    usleep(150000);
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_TOUCHPAD) && data.touch_count==0);
    ping_on=0;
    inject(path,"touchpad r3");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_TOUCHPAD) && (data.buttons & BTN_R3) && pings==1);
    inject(path,"");
    pad_read_state(1,&data);
    /* I5 gather the party (the host): touchpad held + L3 gathers, neither button reaches the game. */
    usleep(150000);
    pad_read_state(1,&data);
    ping_on=1; gather_on=1;
    inject(path,"touchpad");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_TOUCHPAD) && data.touch_count==0);
    inject(path,"touchpad l3");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & (BTN_TOUCHPAD|BTN_L3)) && data.touch_count==0 &&
           gathers==1 && pings==1);
    inject(path,"l3");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_L3) && gathers==1); /* held back until released */
    inject(path,"");
    assert(pad_read_state(1,&data)==0 && data.buttons==0);
    inject(path,"l3");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_L3) && gathers==1); /* L3 alone: the game's */
    inject(path,"");
    pad_read_state(1,&data);
    /* Pings off on the host: touchpad + R3 is the game's R3, touchpad + L3 still gathers. */
    ping_on=0;
    inject(path,"touchpad");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_TOUCHPAD));
    inject(path,"touchpad r3");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_R3) && !(data.buttons & BTN_TOUCHPAD) && pings==1);
    inject(path,"touchpad");
    pad_read_state(1,&data);
    inject(path,"touchpad l3");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & (BTN_TOUCHPAD|BTN_L3)) && gathers==2);
    inject(path,"");
    assert(pad_read_state(1,&data)==0 && data.buttons==0 && data.touch_count==0); /* no gestures click */
    /* Both pressed on the same sample (the party director's host_press tap): a gather too. */
    inject(path,"touchpad l3");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & (BTN_TOUCHPAD|BTN_L3)) && gathers==3);
    inject(path,"");
    assert(pad_read_state(1,&data)==0 && data.buttons==0);
    /* A guest (or gathering off): touchpad + L3 is the game's. */
    gather_on=0;
    inject(path,"touchpad l3");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_TOUCHPAD) && (data.buttons & BTN_L3) && gathers==3);
    inject(path,"");
    pad_read_state(1,&data);
    /* Party text chat: touchpad held + L1 opens the preset list and reaches the game as neither; with chat off it is the
     * game's L1 (touchpad held back until released). */
    chat_on=1;
    inject(path,"touchpad");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_TOUCHPAD));
    inject(path,"touchpad l1");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & (BTN_TOUCHPAD|BTN_L1)) && data.touch_count==0 && chats==1);
    inject(path,"l1");
    assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_L1) && chats==1); /* held back until released */
    inject(path,"");
    assert(pad_read_state(1,&data)==0 && data.buttons==0 && data.touch_count==0);
    inject(path,"l1");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_L1) && chats==1); /* L1 alone: the game's */
    inject(path,"");
    pad_read_state(1,&data);
    chat_on=0;
    inject(path,"touchpad");
    pad_read_state(1,&data);
    inject(path,"touchpad l1");
    assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_L1) && chats==1);
    inject(path,"");
    pad_read_state(1,&data);
    usleep(150000);
    pad_read_state(1,&data);
    /* Button prompts in the runtime: the device used last (a scripted keyboard key, a scripted pad
     * button), the set (the virtual pad's type, prompt_style), labels from the bindings
     * (key.cross=X, Space; pad.cross=b; pad.r1=righttrigger), a redraw after a rebinding. */
    {
        char l[32];
        test_prompt_logic();
        const SDL_GamepadType pad_type=SDL_GetGamepadType(gamepad);
        const int pad_set=prompt_set_for_type(pad_type);
        assert(pad_set!=PROMPT_SET_PLAYSTATION);
        inject(path,"keyhold=Space");
        assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_CROSS));
        assert(runtime_pad_prompt_set()==PROMPT_SET_KEYBOARD);
        unsigned gen=runtime_pad_prompt_generation();
        assert(gen!=0);
        assert(runtime_pad_prompt("cross",1,l,sizeof l)=='K' && !strcmp(l,"X"));
        assert(runtime_pad_prompt("options",1,l,sizeof l)=='K' && !strcmp(l,"F1"));
        assert(runtime_pad_prompt("up",0,l,sizeof l)=='K' && !strcmp(l,"\xe2\x86\x91"));
        assert(runtime_pad_prompt("touchpad_right",1,l,sizeof l)=='K' && !strcmp(l,"Bksp"));
        assert(runtime_pad_prompt("nothing",1,l,sizeof l)==0);
        inject(path,"cross");
        assert(pad_read_state(1,&data)==0 && runtime_pad_prompt_set()==pad_set);
        assert(runtime_pad_prompt_generation()!=gen);
        gen=runtime_pad_prompt_generation();
        assert(runtime_pad_prompt("cross",1,l,sizeof l)=='F' && !strcmp(l,pad_set==PROMPT_SET_NINTENDO ? "A" : "B"));
        assert(runtime_pad_prompt("r1",1,l,sizeof l)=='S' && !strcmp(l,pad_set==PROMPT_SET_NINTENDO ? "ZR" : "RT"));
        assert(runtime_pad_prompt("move_up",0,l,sizeof l)=='C' && !strcmp(l,"LS"));
        assert(runtime_pad_prompt("up",0,l,sizeof l)==0); /* the d-pad: the game's icon */
        assert(pad_read_state(1,&data)==0 && runtime_pad_prompt_generation()==gen); /* no change: no redraw */
        prompt_style_setting=PROMPT_STYLE_NINTENDO;
        inject(path,"");
        assert(pad_read_state(1,&data)==0 && runtime_pad_prompt_set()==PROMPT_SET_NINTENDO);
        assert(runtime_pad_prompt("cross",1,l,sizeof l)=='F' && !strcmp(l,"A")); /* pad.cross=b: East */
        assert(runtime_pad_prompt("circle",1,l,sizeof l)=='F' && !strcmp(l,"B")); /* pad.circle=a: South */
        prompt_style_setting=PROMPT_STYLE_PLAYSTATION;
        assert(pad_read_state(1,&data)==0 && runtime_pad_prompt_set()==PROMPT_SET_PLAYSTATION &&
               runtime_pad_prompt("cross",1,l,sizeof l)==0);
        prompt_style_setting=PROMPT_STYLE_KEYBOARD;
        inject(path,"cross");
        assert(pad_read_state(1,&data)==0 && runtime_pad_prompt_set()==PROMPT_SET_KEYBOARD);
        prompt_style_setting=PROMPT_STYLE_AUTO;
        assert(pad_read_state(1,&data)==0 && runtime_pad_prompt_set()==pad_set);
        /* A key rebound (the in-game menu writes the line, bumps the generation): drawn again. */
        const char rebound2[]="upscaler=fsr3\nkey.cross=Return\nmkkey.r1=Mouse Right\n";
        assert(bb_test_write_file(config,rebound2,sizeof(rebound2)-1)==0);
        ++bind_generation;
        gen=runtime_pad_prompt_generation();
        inject(path,"keyhold=Return");
        assert(pad_read_state(1,&data)==0 && (data.buttons & BTN_CROSS) && runtime_pad_prompt_set()==PROMPT_SET_KEYBOARD);
        assert(runtime_pad_prompt_generation()!=gen);
        assert(runtime_pad_prompt("cross",1,l,sizeof l)=='K' && !strcmp(l,"\xe2\x86\xb5"));
        /* Mouse & keyboard mode: the mouse scheme's buttons, a bound mouse button, mouse look. */
        mk_mode=1;
        inject(path,"keyhold=E");
        assert(pad_read_state(1,&data)==0 && runtime_pad_mouse_look());
        assert(runtime_pad_prompt("r1",1,l,sizeof l)=='M' && !strcmp(l,"Right"));
        assert(runtime_pad_prompt("r2",1,l,sizeof l)=='M' && !strcmp(l,"\xe2\x87\xa7Left"));
        assert(runtime_pad_prompt("l2",1,l,sizeof l)==0); /* Mouse Right is R1 now, no L2 key */
        assert(runtime_pad_prompt("r3",1,l,sizeof l)=='M' && !strcmp(l,"Middle"));
        assert(runtime_pad_prompt("cross",1,l,sizeof l)=='K' && !strcmp(l,"E"));
        assert(runtime_pad_prompt("up",0,l,sizeof l)=='K' && !strcmp(l,"\xe2\x86\x91"));
        mk_mode=0;
        assert(bb_test_write_file(config,controls,sizeof(controls)-1)==0);
        ++bind_generation;
        inject(path,"");
        pad_read_state(1,&data);
        assert(!runtime_pad_mouse_look());
        /* Remapped touchpad halves from the UI: touchpad (left click / gestures) = rshift,
         * touchpad_right (right click / personal effects) = enter. Works in classic and M&K. */
        const char tp_rebind[]="key.touchpad=rshift\nkey.touchpad_right=enter\n"
                               "mkkey.touchpad=rshift\nmkkey.touchpad_right=enter\n";
        assert(bb_test_write_file(config,tp_rebind,sizeof(tp_rebind)-1)==0);
        ++bind_generation;
        for (int mode=0; mode<=1; ++mode) {
            mk_mode=mode;
            inject(path,"keyhold=rshift");
            assert(pad_read_state(1,&data)==0);
            assert((data.buttons & BTN_TOUCHPAD) && data.touch_count==1);
            assert(data.touches[0].x==480 && data.touches[0].y==471 && data.touches[0].id>0);
            inject(path,"keyhold=enter");
            assert(pad_read_state(1,&data)==0);
            assert((data.buttons & BTN_TOUCHPAD) && data.touch_count==1);
            assert(data.touches[0].x==1440 && data.touches[0].y==471 && data.touches[0].id>0);
            inject(path,"");
            assert(pad_read_state(1,&data)==0 && !(data.buttons & BTN_TOUCHPAD) && data.touch_count==0);
        }
        mk_mode=0;
    }
    /* Two gamepads (BB_PAD_FOLLOW; from Supermedo/bloodborne_pc ec6f5b3c's test, adapted): the game reads the first
     * until the other one gets input. */
    {
        inject(path,"");
        for (int b=0; b<SDL_GAMEPAD_BUTTON_COUNT; ++b) SDL_SetJoystickVirtualButton(joystick,b,false);
        SDL_UpdateJoysticks();
        SDL_UpdateGamepads();
        pad_scan_us=0;
        assert(pad_read_state(1,&data)==0);
        SDL_Gamepad *first=gamepad;
        assert(first && pad_slot_count==1);
        desc.name="bbport second controller";
        desc.ntouchpads=0;
        desc.touchpads=NULL;
        SDL_JoystickID id2=SDL_AttachVirtualJoystick(&desc);
        assert(id2!=0);
        SDL_Joystick *second=SDL_OpenJoystick(id2);
        assert(second);
        assert(SDL_SetJoystickVirtualButton(second,SDL_GAMEPAD_BUTTON_EAST,true)); /* held when found: no press */
        SDL_UpdateJoysticks();
        SDL_UpdateGamepads();
        pad_scan_us=0; /* the next read looks for new gamepads */
        assert(pad_read_state(1,&data)==0 && gamepad==first && pad_slot_count==2);
        assert(SDL_SetJoystickVirtualButton(second,SDL_GAMEPAD_BUTTON_SOUTH,true)); /* a press */
        SDL_UpdateJoysticks();
        SDL_UpdateGamepads();
        assert(pad_read_state(1,&data)==0 && gamepad!=first);
        assert(pad_read_state(1,&data)==0 && gamepad!=first); /* still held: stays */
        assert(SDL_SetJoystickVirtualAxis(joystick,SDL_GAMEPAD_AXIS_LEFTX,30000)); /* the first one's stick */
        SDL_UpdateJoysticks();
        SDL_UpdateGamepads();
        assert(pad_read_state(1,&data)==0 && gamepad==first);
        /* Both pressed at once (devices that mirror each other): the read one stays. */
        assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_NORTH,true));
        assert(SDL_SetJoystickVirtualButton(second,SDL_GAMEPAD_BUTTON_NORTH,true));
        SDL_UpdateJoysticks();
        SDL_UpdateGamepads();
        assert(pad_read_state(1,&data)==0 && gamepad==first);
        /* BB_PAD_FOLLOW=0 would keep the first: the switch is the only difference, covered by pad_follow. */
        assert(SDL_SetJoystickVirtualButton(joystick,SDL_GAMEPAD_BUTTON_NORTH,false));
        assert(SDL_SetJoystickVirtualAxis(joystick,SDL_GAMEPAD_AXIS_LEFTX,0));
        SDL_CloseJoystick(second);
        assert(SDL_DetachVirtualJoystick(id2));
        SDL_UpdateJoysticks();
        SDL_UpdateGamepads();
        pad_scan_us=0;
        assert(pad_read_state(1,&data)==0 && gamepad==first && pad_slot_count==1);
        for (int i=0; i<pad_slot_count; ++i) SDL_CloseGamepad(pad_slots[i].pad);
        pad_slot_count=0;
        puts("PASS: following the gamepad with input");
    }
    SDL_CloseJoystick(joystick);
    if (gamepad) SDL_CloseGamepad(gamepad);
    gamepad=NULL;
    assert(SDL_DetachVirtualJoystick(id));
    SDL_Quit();
    unlink(path);
    unlink(config);
    puts("PASS: pad ABI, debug camera chord, left/right clicks, SDL touch coordinates, overlay capture, controls, mouse & keyboard mode, mouse bindings and wheel");
}
