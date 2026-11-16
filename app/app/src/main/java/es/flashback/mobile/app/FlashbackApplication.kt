package es.flashback.mobile.app

import android.app.Application
import android.net.ConnectivityManager
import android.net.Network
import androidx.lifecycle.*
import androidx.room.Room
import es.flashback.mobile.data.local.FlashbackDatabase
import es.flashback.mobile.data.local.MIGRATION_1_2
import es.flashback.mobile.data.local.MIGRATION_2_3
import es.flashback.mobile.data.local.MIGRATION_3_4
import es.flashback.mobile.data.repository.Repository
import es.flashback.mobile.security.*
import es.flashback.mobile.sync.*

class FlashbackApplication : Application(), DefaultLifecycleObserver {
    lateinit var repository: Repository; private set
    lateinit var sync: SyncCoordinator; private set
    override fun onCreate() {
        super<Application>.onCreate()
        val db = Room.databaseBuilder(this, FlashbackDatabase::class.java, "flashback.db").addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4).build()
        repository = Repository(db, Preferences(this), TokenVault(this))
        sync = SyncCoordinator(repository)
        ProcessLifecycleOwner.get().lifecycle.addObserver(this)
        SyncWorker.periodic(this)
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) { SyncWorker.enqueue(this@FlashbackApplication) }
        })
    }
    override fun onStart(owner: LifecycleOwner) { SyncWorker.enqueue(this) }
}
