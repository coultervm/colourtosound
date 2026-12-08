package com.colourtosound

import android.Manifest
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.hardware.camera2.CaptureRequest
import android.media.AudioManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.util.Size
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.camera2.interop.Camera2CameraControl
import androidx.camera.camera2.interop.CaptureRequestOptions
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.core.AspectRatio
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.AspectRatioStrategy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import java.util.concurrent.Executors
import kotlin.math.roundToInt

class MainActivity : ComponentActivity() {

    private val params = Params()
    private val audio = AudioEngine(params)
    private val pipeline = Pipeline(params)            // only touched on the analysis thread
    private val analysisExecutor = Executors.newSingleThreadExecutor()
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var prefs: SharedPreferences

    private lateinit var previewView: PreviewView
    private lateinit var gridOverlay: GridOverlay
    private lateinit var settingsPanel: View
    private lateinit var settingsBox: LinearLayout
    private lateinit var soundButton: Button
    private lateinit var message: TextView

    private var cameraProvider: ProcessCameraProvider? = null
    private var camera: Camera? = null

    // settings that are not in Params
    @Volatile private var frontCamera = false
    private var autoCamera = true          // auto white balance + auto exposure
    private var cameraBias = 0             // -100..100, nudges the auto exposure
    private var trigSens = 75              // 0..100, mapped to Params.change
    private var showGrid = true
    private var soundOn = true

    // widgets that depend on the play style
    private var noteLenSeek: SeekBar? = null
    private var trigSeek: SeekBar? = null
    private var modeHint: TextView? = null
    private var biasSeek: SeekBar? = null

    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) startCamera()
        else message.apply { text = "Camera permission is needed. Enable it in Settings > Apps > Colour to Sound."; visibility = View.VISIBLE }
    }

    // ------------------------------------------------------------ lifecycle --

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        volumeControlStream = AudioManager.STREAM_MUSIC
        prefs = getSharedPreferences("settings", MODE_PRIVATE)
        loadPrefs()
        buildUi()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
            startCamera()
        else permission.launch(Manifest.permission.CAMERA)
    }

    override fun onResume() {
        super.onResume()
        if (soundOn) audio.start()
    }

    override fun onPause() {
        audio.stop()
        super.onPause()
    }

    override fun onDestroy() {
        analysisExecutor.shutdown()
        super.onDestroy()
    }

    // --------------------------------------------------------------- camera --

    private fun startCamera() {
        val future = ProcessCameraProvider.getInstance(this)
        future.addListener({
            cameraProvider = future.get()
            bindCamera()
        }, ContextCompat.getMainExecutor(this))
    }

    private fun bindCamera() {
        val provider = cameraProvider ?: return
        provider.unbindAll()
        val selector = if (frontCamera) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
        val available = try { provider.hasCamera(selector) } catch (e: Exception) { false }
        if (!available) {
            message.apply { text = "No ${if (frontCamera) "front" else "back"} camera found."; visibility = View.VISIBLE }
            return
        }

        // Both use cases ask for 4:3, so the preview and the analysed picture cover the same view.
        val ratio = AspectRatioStrategy(AspectRatio.RATIO_4_3, AspectRatioStrategy.FALLBACK_RULE_AUTO)
        val preview = Preview.Builder()
            .setResolutionSelector(ResolutionSelector.Builder().setAspectRatioStrategy(ratio).build())
            .build().also { it.setSurfaceProvider(previewView.surfaceProvider) }
        val analysis = ImageAnalysis.Builder()
            .setResolutionSelector(
                ResolutionSelector.Builder()
                    .setAspectRatioStrategy(ratio)
                    .setResolutionStrategy(ResolutionStrategy(Size(640, 480),
                        ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                    .build())
            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
            .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
            .build().also { a -> a.setAnalyzer(analysisExecutor) { image -> analyze(image) } }

        try {
            camera = provider.bindToLifecycle(this, selector, preview, analysis)
            message.visibility = View.GONE
        } catch (e: Exception) {
            Log.e(TAG, "bind failed", e)
            message.apply { text = "Could not start the camera: ${e.message}"; visibility = View.VISIBLE }
            return
        }
        applyCameraSettings()
        // Locked mode: give auto-exposure a moment to settle first, then freeze it.
        if (!autoCamera) handler.postDelayed({ applyCameraSettings() }, 1500)
    }

    /**
     * Auto mode (default): the camera runs its own white balance and exposure, plus a brightness nudge.
     * Locked mode: AE and AWB are frozen at whatever they have settled to, so the same real colour
     * keeps giving the same note (this is what the original script did by default).
     */
    @androidx.annotation.OptIn(ExperimentalCamera2Interop::class)
    private fun applyCameraSettings() {
        val cam = camera ?: return
        try {
            val opts = CaptureRequestOptions.Builder()
                .setCaptureRequestOption(CaptureRequest.CONTROL_AWB_LOCK, !autoCamera)
                .setCaptureRequestOption(CaptureRequest.CONTROL_AE_LOCK, !autoCamera)
                .build()
            Camera2CameraControl.from(cam.cameraControl).setCaptureRequestOptions(opts)
        } catch (e: Exception) {
            Log.w(TAG, "could not set AE/AWB lock", e)
        }
        val es = cam.cameraInfo.exposureState
        if (es.isExposureCompensationSupported && autoCamera) {
            val r = es.exposureCompensationRange
            val idx = if (cameraBias >= 0) cameraBias / 100.0 * r.upper else -cameraBias / 100.0 * r.lower
            cam.cameraControl.setExposureCompensationIndex(idx.roundToInt().coerceIn(r.lower, r.upper))
        }
        biasSeek?.isEnabled = autoCamera && es.isExposureCompensationSupported
    }

    private fun analyze(image: ImageProxy) {
        try {
            val w = image.width; val h = image.height
            val rotation = image.imageInfo.rotationDegrees
            val sideways = rotation % 180 != 0
            val uw = if (sideways) h else w
            val uh = if (sideways) w else h
            val d = Params.DETAIL[params.detail]
            val gy = if (uw >= uh) d[0] else d[1]
            val gx = if (uw >= uh) d[1] else d[0]
            val plane = image.planes[0]
            val small = DoubleArray(gy * gx * 3)
            TileSampler.sample(plane.buffer, w, h, plane.rowStride, plane.pixelStride,
                rotation, frontCamera, gy, gx, small)
            val t = pipeline.process(small, gy, gx, System.nanoTime() / 1e9)
            audio.targets = t
            gridOverlay.update(t, uw, uh)
        } catch (e: Exception) {
            Log.w(TAG, "frame skipped", e)
        } finally {
            image.close()
        }
    }

    // ------------------------------------------------------------------- UI --

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun buildUi() {
        val root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }

        previewView = PreviewView(this).apply {
            scaleType = PreviewView.ScaleType.FIT_CENTER
            implementationMode = PreviewView.ImplementationMode.COMPATIBLE
        }
        gridOverlay = GridOverlay(this).apply { showGrid = this@MainActivity.showGrid }
        root.addView(previewView, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        root.addView(gridOverlay, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)

        // top bar
        val bar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER }
        soundButton = Button(this).apply {
            text = if (soundOn) "Sound: ON" else "Sound: OFF"
            setOnClickListener {
                soundOn = !soundOn
                text = if (soundOn) "Sound: ON" else "Sound: OFF"
                if (soundOn) audio.start() else audio.stop()
                savePrefs()
            }
        }
        val flip = Button(this).apply {
            text = "Flip camera"
            setOnClickListener { frontCamera = !frontCamera; savePrefs(); bindCamera() }
        }
        val gear = Button(this).apply {
            text = "Settings"
            setOnClickListener {
                settingsPanel.visibility = if (settingsPanel.visibility == View.VISIBLE) View.GONE else View.VISIBLE
            }
        }
        for (b in listOf(soundButton, flip, gear)) bar.addView(b, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        root.addView(bar, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP))

        message = TextView(this).apply {
            setTextColor(Color.WHITE); setBackgroundColor(0xCC000000.toInt()); setPadding(dp(16), dp(12), dp(16), dp(12))
            visibility = View.GONE
        }
        root.addView(message, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER))

        // settings panel
        settingsBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(8), dp(16), dp(24)) }
        val scroll = ScrollView(this).apply { addView(settingsBox) }
        settingsPanel = scroll.also { it.setBackgroundColor(0xF5FFFFFF.toInt()); it.visibility = View.GONE }
        val panelH = (resources.displayMetrics.heightPixels * 0.62).toInt()
        root.addView(settingsPanel, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, panelH, Gravity.BOTTOM))

        setContentView(root)
        buildSettings()
    }

    private fun header(title: String) {
        settingsBox.addView(TextView(this).apply {
            text = title; textSize = 13f; setTypeface(typeface, Typeface.BOLD)
            setTextColor(0xFF37474F.toInt()); setPadding(0, dp(16), 0, dp(2))
        })
    }

    private fun label(text: String) = TextView(this).apply { this.text = text; setPadding(0, dp(8), 0, 0) }

    private fun slider(name: String, min: Int, max: Int, value: Int, fmt: (Int) -> String, onChange: (Int) -> Unit): SeekBar {
        val tv = label("$name: ${fmt(value)}")
        val sb = SeekBar(this).apply {
            this.max = max - min
            progress = (value - min).coerceIn(0, max - min)
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(s: SeekBar?, progress: Int, fromUser: Boolean) {
                    val v = progress + min
                    tv.text = "$name: ${fmt(v)}"
                    if (fromUser) { onChange(v); savePrefs() }
                }
                override fun onStartTrackingTouch(s: SeekBar?) {}
                override fun onStopTrackingTouch(s: SeekBar?) {}
            })
        }
        settingsBox.addView(tv); settingsBox.addView(sb)
        return sb
    }

    private fun spinner(name: String, items: Array<String>, selected: Int, onPick: (Int) -> Unit) {
        settingsBox.addView(label(name))
        val sp = Spinner(this)
        sp.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, items).also {
            it.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        }
        sp.setSelection(selected)
        sp.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) {
                onPick(pos); savePrefs()
            }
            override fun onNothingSelected(p: AdapterView<*>?) {}
        }
        settingsBox.addView(sp)
    }

    private fun toggle(text: String, checked: Boolean, onChange: (Boolean) -> Unit) {
        settingsBox.addView(Switch(this).apply {
            this.text = text; isChecked = checked; setPadding(0, dp(10), 0, dp(4))
            setOnCheckedChangeListener { _, on -> onChange(on); savePrefs() }
        })
    }

    private fun updateEnabled() {
        val on = params.mode != Music.HOLD       // Hold has no notes that fire or fade
        for (s in listOf(noteLenSeek, trigSeek)) { s?.isEnabled = on; s?.alpha = if (on) 1f else 0.4f }
    }

    private fun buildSettings() {
        settingsBox.removeAllViews()

        header("SOUND")
        slider("Volume", 0, 100, (params.master * 100).roundToInt(), { "$it%" }) { params.master = it / 100.0 }
        spinner("Play style", Music.MODE_LABELS, params.mode) {
            params.mode = it
            modeHint?.text = Music.MODE_HINTS[it]
            updateEnabled()
        }
        modeHint = TextView(this).apply { text = Music.MODE_HINTS[params.mode]; textSize = 12f; setTextColor(0xFF607D8B.toInt()) }
        settingsBox.addView(modeHint)
        noteLenSeek = slider("Note length", 1, 50, (params.noteLen * 10).roundToInt(), { "%.1f s".format(it / 10.0) }) {
            params.noteLen = it / 10.0
        }
        trigSeek = slider("Trigger sensitivity", 0, 100, trigSens, { "$it%" }) {
            trigSens = it; params.change = 0.02 + 0.40 * (1.0 - it / 100.0)
        }

        header("PITCH")
        spinner("Scale", Music.SCALE_LABELS, params.scale) { params.scale = it }
        toggle("Key follows the main colour", params.keyFollowsColour) { params.keyFollowsColour = it }
        slider("Octave shift", -3, 3, params.octaveShift, { "%+d".format(it) }) { params.octaveShift = it }

        header("PICTURE")
        slider("Light sensitivity", 25, 400, (params.sensitivity * 100).roundToInt(), { "$it%" }) { params.sensitivity = it / 100.0 }
        slider("Detail (tiles)", 1, 4, params.detail + 1, {
            val d = Params.DETAIL[it - 1]; "${Params.DETAIL_LABELS[it - 1]}  (${d[0]}x${d[1]})"
        }) { params.detail = it - 1 }
        toggle("Show note grid", showGrid) { showGrid = it; gridOverlay.showGrid = it; gridOverlay.postInvalidateOnAnimation() }

        header("CAMERA")
        toggle("Auto white balance & brightness", autoCamera) {
            autoCamera = it
            applyCameraSettings()
        }
        settingsBox.addView(TextView(this).apply {
            text = "On: the camera adapts to the light. Off: colours are frozen so the same colour always makes the same note."
            textSize = 12f; setTextColor(0xFF607D8B.toInt())
        })
        biasSeek = slider("Brightness adjust", -100, 100, cameraBias, { "%+d".format(it) }) {
            cameraBias = it; applyCameraSettings()
        }

        settingsBox.addView(Button(this).apply {
            text = "Reset to defaults"
            setOnClickListener {
                params.resetToDefaults()
                trigSens = 75; params.change = 0.12
                autoCamera = true; cameraBias = 0; showGrid = true; gridOverlay.showGrid = true
                savePrefs(); buildSettings(); applyCameraSettings()
            }
        })
        updateEnabled()
        applyCameraSettings()
    }

    // ---------------------------------------------------------- persistence --

    private fun loadPrefs() {
        params.master = prefs.getFloat("master", 0.8f).toDouble()
        params.mode = prefs.getInt("mode", Music.HYBRID).coerceIn(0, Music.MODE_LABELS.size - 1)
        params.scale = prefs.getInt("scale", 2).coerceIn(0, Music.SCALES.size - 1)
        params.keyFollowsColour = prefs.getBoolean("keyFollows", true)
        params.octaveShift = prefs.getInt("octave", 0).coerceIn(-3, 3)
        params.sensitivity = prefs.getFloat("sensitivity", 1.0f).toDouble()
        params.noteLen = prefs.getFloat("noteLen", 0.5f).toDouble()
        params.detail = prefs.getInt("detail", 1).coerceIn(0, Params.DETAIL.size - 1)
        trigSens = prefs.getInt("trigSens", 75)
        params.change = 0.02 + 0.40 * (1.0 - trigSens / 100.0)
        autoCamera = prefs.getBoolean("autoCamera", true)
        cameraBias = prefs.getInt("cameraBias", 0)
        showGrid = prefs.getBoolean("showGrid", true)
        soundOn = prefs.getBoolean("soundOn", true)
        frontCamera = prefs.getBoolean("front", false)
    }

    private fun savePrefs() {
        prefs.edit()
            .putFloat("master", params.master.toFloat())
            .putInt("mode", params.mode)
            .putInt("scale", params.scale)
            .putBoolean("keyFollows", params.keyFollowsColour)
            .putInt("octave", params.octaveShift)
            .putFloat("sensitivity", params.sensitivity.toFloat())
            .putFloat("noteLen", params.noteLen.toFloat())
            .putInt("detail", params.detail)
            .putInt("trigSens", trigSens)
            .putBoolean("autoCamera", autoCamera)
            .putInt("cameraBias", cameraBias)
            .putBoolean("showGrid", showGrid)
            .putBoolean("soundOn", soundOn)
            .putBoolean("front", frontCamera)
            .apply()
    }

    companion object { private const val TAG = "ColourToSound" }
}
