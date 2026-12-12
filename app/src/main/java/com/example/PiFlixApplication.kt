package com.example

import android.app.Application
import com.example.data.local.OfflineDatabase
import com.example.data.preferences.SessionPreferences
import com.example.data.remote.NetworkModule
import com.example.data.repository.OfflineRepository
import com.example.data.repository.PiFlixRepository
import com.example.media.PlayerControllerHolder
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking

class PiFlixApplication : Application() {

  val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

  lateinit var sessionPreferences: SessionPreferences
    private set
  lateinit var networkModule: NetworkModule
    private set
  lateinit var offlineDatabase: OfflineDatabase
    private set
  lateinit var offlineRepository: OfflineRepository
    private set
  lateinit var repository: PiFlixRepository
    private set
  lateinit var playerHolder: PlayerControllerHolder
    private set

  override fun onCreate() {
    super.onCreate()
    sessionPreferences = SessionPreferences(this)
    networkModule = NetworkModule(this)
    offlineDatabase = OfflineDatabase.getInstance(this)
    offlineRepository = OfflineRepository(this, offlineDatabase.offlineMediaDao())
    repository = PiFlixRepository(
      context = this,
      preferences = sessionPreferences,
      network = networkModule,
      offlineDao = offlineDatabase.offlineMediaDao()
    )

    // Preload active server credentials synchronously so MediaLibraryService & Android Auto work immediately
    runBlocking(Dispatchers.IO) {
      val initial = sessionPreferences.getCurrentSession()
      networkModule.updateCredentials(initial.baseUrl, initial.token)
    }

    appScope.launch(Dispatchers.IO) {
      sessionPreferences.sessionFlow.collect { state ->
        networkModule.updateCredentials(state.baseUrl, state.token)
      }
    }

    playerHolder = PlayerControllerHolder(this, repository, appScope)
  }
}
