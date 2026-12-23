#include "audio/effects/amp/bass_pre_amplifier.h"
#include <math.h>
static int basic(void){gp100_bass_pre_amplifier_t a;float x[2]={.001f,-.5f},v;size_t i;if(!gp100_bass_pre_amplifier_reset(&a,50,false,50,50,50))return 1;v=a.volume;if(!gp100_bass_pre_amplifier_process(&a,99,true,99,99,99,x,1,false)||x[0]!=.001f||x[1]!=-.5f||a.volume<=v)return 2;for(i=0;i<4096;i++){x[0]=sinf(6.2831855f*i/89.f)*.001f;if(!gp100_bass_pre_amplifier_process(&a,65,(i&1)!=0,55,60,65,x,1,true)||!isfinite(x[0])||x[0]!=x[1])return 3;}if(gp100_bass_pre_amplifier_reset(NULL,0,0,0,0,0)||gp100_bass_pre_amplifier_reset(&a,100,0,0,0,0)||gp100_bass_pre_amplifier_process(&a,0,0,0,0,100,NULL,0,true))return 4;return 0;}

/* Bright switched back to a pair of filters that last ran on other input:
 * the block after the switch must not step further than the steady output
 * does (the stale state made a step six times as large). */
static int bright_switch_is_smooth(void)
{
    static gp100_bass_pre_amplifier_t a;
    float block[128], previous = 0.f, steady = 0.f, after = 0.f;
    size_t n, i;
    if (!gp100_bass_pre_amplifier_reset(&a, 70, false, 50, 50, 50))
        return 1;
    for (n = 0; n < 4u * 4096u; n += 64u)
    {
        bool bright = (n / 4096u) % 2u == 1u;
        for (i = 0; i < 64u; ++i)
            block[2u * i] = block[2u * i + 1u] =
                .316f * sinf(6.2831855f * 110.f * (float)(n + i) / 44100.f);
        if (!gp100_bass_pre_amplifier_process(&a, 70, bright, 50, 50, 50,
                                              block, 64, true))
            return 2;
        for (i = 0; i < 64u; ++i)
        {
            float step = fabsf(block[2u * i] - previous);
            previous = block[2u * i];
            if (n == 3u * 4096u)
                after = fmaxf(after, step);
            else if (n > 3u * 4096u + 1024u)
                steady = fmaxf(steady, step);
        }
    }
    return after > 1.5f * steady ? 3 : 0;
}
int main(void)
{
    int failed = basic();
    if (failed)
        return failed;
    failed = bright_switch_is_smooth();
    return failed ? 10 + failed : 0;
}
