<?php

use App\Http\Controllers\AgentController;
use Illuminate\Support\Facades\Route;

Route::controller(AgentController::class)->group(function () {
    Route::get('/', 'chat')->name('chat');
    Route::post('/chat', 'send')->name('send');
    Route::delete('/chat', 'clear')->name('clear');
    Route::get('/files/{id}/download', 'download')->whereUuid('id')->name('download');
    Route::delete('/schedules/{id}', 'stop')->whereUuid('id')->name('stop');
    Route::get('/{section}/{id}', 'show')->whereIn('section', ['clients', 'reports'])->whereUuid('id')->name('show');
    Route::get('/{section}', 'index')->name('list');
});
