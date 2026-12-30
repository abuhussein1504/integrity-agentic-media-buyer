<?php

namespace App\Http\Requests;

use Illuminate\Foundation\Http\FormRequest;

class SendMessageRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true; // Local test panel: the API does the authorization.
    }

    public function rules(): array
    {
        return ['message' => ['required', 'string', 'max:4000']];
    }
}
