package es.bitacora.mobile.app

import android.app.Application
import android.net.ConnectivityManager
import android.net.Network
import androidx.lifecycle.*
import androidx.room.Room
import es.bitacora.mobile.data.local.BitacoraDatabase
import es.bitacora.mobile.data.repository.Repository
import es.bitacora.mobile.security.*
import es.bitacora.mobile.sync.*

class BitacoraApplication : Application(), DefaultLifecycleObserver {
    lateinit var repository: Repository; private set
    lateinit var sync: SyncCoordinator; private set
    override fun onCreate() {
        super<Application>.onCreate()
        val db = Room.databaseBuilder(this, BitacoraDatabase::class.java, "bitacora.db").build()
        repository = Repository(db, Preferences(this), TokenVault(this))
        sync = SyncCoordinator(repository)
        ProcessLifecycleOwner.get().lifecycle.addObserver(this)
        SyncWorker.periodic(this)
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) { SyncWorker.enqueue(this@BitacoraApplication) }
        })
    }
    override fun onStart(owner: LifecycleOwner) { SyncWorker.enqueue(this) }
}
