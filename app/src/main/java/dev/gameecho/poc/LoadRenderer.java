package dev.gameecho.poc;

import android.opengl.GLES30;
import android.opengl.GLSurfaceView;
import org.json.JSONArray;
import org.json.JSONObject;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import javax.microedition.khronos.egl.EGLConfig;
import javax.microedition.khronos.opengles.GL10;

final class LoadRenderer implements GLSurfaceView.Renderer {
    volatile boolean ready = false;
    volatile String error = "";
    private volatile Profile profile;
    private volatile long start;
    private int program;
    private final FloatBuffer vertices = ByteBuffer.allocateDirect(24).order(ByteOrder.nativeOrder()).asFloatBuffer();
    private final JSONArray frames = new JSONArray();
    private int recordedFrames = 0;

    LoadRenderer() { vertices.put(new float[]{-1, -1, 3, -1, -1, 3}).position(0); }

    private int shader(int type, String source) {
        int shader = GLES30.glCreateShader(type);
        GLES30.glShaderSource(shader, source); GLES30.glCompileShader(shader);
        int[] ok = new int[1]; GLES30.glGetShaderiv(shader, GLES30.GL_COMPILE_STATUS, ok, 0);
        if (ok[0] == 0) throw new IllegalStateException(GLES30.glGetShaderInfoLog(shader));
        return shader;
    }

    @Override public void onSurfaceCreated(GL10 unused, EGLConfig config) {
        ready = false;
        try {
            int vs = shader(GLES30.GL_VERTEX_SHADER, "#version 300 es\nlayout(location=0) in vec2 p; void main(){gl_Position=vec4(p,0.,1.);}");
            int fs = shader(GLES30.GL_FRAGMENT_SHADER, "#version 300 es\nprecision highp float; out vec4 color; uniform float phase; void main(){vec2 q=gl_FragCoord.xy/512.; for(int i=0;i<32;i++){q=fract(q*1.013+vec2(sin(q.y+phase),cos(q.x-phase))*.11);} color=vec4(q,.3,1.);}");
            program = GLES30.glCreateProgram(); GLES30.glAttachShader(program, vs); GLES30.glAttachShader(program, fs); GLES30.glLinkProgram(program);
            int[] ok = new int[1]; GLES30.glGetProgramiv(program, GLES30.GL_LINK_STATUS, ok, 0);
            GLES30.glDeleteShader(vs); GLES30.glDeleteShader(fs);
            if (ok[0] == 0) throw new IllegalStateException(GLES30.glGetProgramInfoLog(program));
            ready = true;
        } catch (Exception exception) { error = exception.toString(); }
    }

    @Override public void onSurfaceChanged(GL10 unused, int width, int height) { GLES30.glViewport(0, 0, width, height); }

    synchronized void begin(Profile value, long time) {
        while (frames.length() > 0) frames.remove(frames.length() - 1);
        recordedFrames = 0; start = time; profile = value;
    }

    synchronized JSONObject finish() throws Exception {
        profile = null;
        return new JSONObject().put("method", "synthetic GL draws with wall-time budget; not GPU execution timing")
                .put("frames", new JSONArray(frames.toString())).put("shader_error", error);
    }

    synchronized void stop() { profile = null; }

    @Override public synchronized void onDrawFrame(GL10 unused) {
        GLES30.glClearColor(0.06f, 0.10f, 0.16f, 1); GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT);
        Profile p = profile;
        long begin = System.nanoTime();
        if (!ready || p == null || begin < start || begin >= start + p.duration) return;
        long elapsed = begin - start;
        int bin = 0;
        while (bin + 1 < p.offsets.length && elapsed >= p.offsets[bin] + p.spans[bin]) ++bin;
        // Explicit synthetic 60 Hz budget. Observed game FPS is not reconstructed.
        long budget = (long) (16666667 * p.gpuDuty[bin]);
        int draws = 0;
        if (budget > 0) {
            GLES30.glUseProgram(program); GLES30.glEnableVertexAttribArray(0);
            GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 0, vertices);
            do {
                GLES30.glUniform1f(GLES30.glGetUniformLocation(program, "phase"), (float)(elapsed / 1e9 + draws * .01));
                GLES30.glDrawArrays(GLES30.GL_TRIANGLES, 0, 3);
                GLES30.glFinish(); // Includes submission + wait cost, deliberately not labeled pure GPU time.
                ++draws;
            } while (draws < 128 && System.nanoTime() - begin < budget);
        }
        int glError = GLES30.glGetError();
        if (glError != GLES30.GL_NO_ERROR) error = "OpenGL error 0x" + Integer.toHexString(glError);
        if (recordedFrames++ < 10000) {
            try { frames.put(new JSONObject().put("offset_ns", elapsed).put("bin", bin).put("draws", draws)
                    .put("budget_ns", budget).put("wall_ns", System.nanoTime() - begin)); }
            catch (Exception exception) { error = exception.toString(); }
        }
    }
}
